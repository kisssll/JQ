"""Передать в Руми выбранные карточки ВКонтакте из локальной базы Lead Finder."""

import argparse
import base64
import json
import os
import re
import sqlite3
import sys
from collections import Counter
from contextlib import closing
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zoneinfo import ZoneInfo

if __package__ in (None, ""):
    # CLI по пути scripts/... запускается и вне корня репозитория.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


REVIEW_BATCH_SIZE = 50
REVIEW_DESCRIPTION = "Описание и перечень услуг уточняются перед публикацией."

HAIR = {"strizhki", "okrashivanie", "ukladka", "narashchivanie_volos", "boroda"}


def payload(connection, selections):
    if not isinstance(selections, list) or not 1 <= len(selections) <= 100:
        raise ValueError("Выберите от 1 до 100 карточек")
    result = []
    for selection in selections:
        if not isinstance(selection, dict) or not {"id", "category", "description"} <= selection.keys() <= {"id", "category", "description", "kind"}:
            raise ValueError("Укажите id, category, description и при необходимости kind")
        lead_id = selection["id"]
        description = selection["description"]
        category = selection["category"]
        if type(lead_id) is not int or category not in HAIR or not isinstance(description, str):
            raise ValueError("Проверьте номер, специализацию и описание")
        row = connection.execute("SELECT facts FROM leads WHERE id = ?", (lead_id,)).fetchone()
        if row is None:
            raise ValueError(f"Лид №{lead_id} недоступен")
        facts = json.loads(row[0])
        vk_id = int(facts.get("owner_id") or 0)
        if not vk_id or not facts.get("city") or not facts.get("name"):
            raise ValueError(f"Лиду №{lead_id} нужны страница ВКонтакте, имя и город")
        post_url = facts.get("post_url") or facts.get("last_work_url") or ""
        post = urlsplit(post_url)
        if post.scheme != "https" or post.netloc not in {"vk.com", "m.vk.com"}:
            raise ValueError(f"Лиду №{lead_id} нужна ссылка на объявление ВКонтакте")
        source_post = post.path.strip("/")
        if not re.fullmatch(r"wall-?[1-9][0-9]{0,18}_[1-9][0-9]{0,18}", source_post):
            raise ValueError(f"У лида №{lead_id} не распознан номер объявления ВКонтакте")
        announced = date.fromisoformat(facts.get("post_date") or facts.get("last_work") or "")
        kind = selection.get("kind", "person" if vk_id > 0 else "organization")
        if kind not in {"person", "organization"} or (kind == "organization" and vk_id > 0):
            raise ValueError(f"Для салона №{lead_id} нужно сообщество ВКонтакте")
        result.append({
            "kind": kind, "vk_id": abs(vk_id),
            "name": facts["name"], "city": facts["city"], "category": category,
            "announced_on": announced.isoformat(), "description": description,
            "source_post": source_post, "synthetic": False,
        })
        if kind == "person" and vk_id < 0:
            result[-1]["vk_kind"] = "community"
    return result


def _auto_category(facts):
    """Точная услуга из публичного названия или однозначной ниши; иначе выбор оператора."""
    names = {
        "маникюр": "manikur", "педикюр": "pedikur", "ресницы": "resnicy", "брови": "brovi",
        "макияж": "makiyazh", "депиляция": "depilyaciya", "массаж": "massazh",
        "косметология": "kosmetologiya",
    }
    niches = facts.get("niches")
    niches = {n.lower() for n in niches if isinstance(n, str)} if isinstance(niches, list) else set()
    explicit = {
        "narashchivanie_volos": r"наращива\w*\s+волос",
        "okrashivanie": r"колорист|мелирован|балаяж|шатуш|окрашива\w*\s+волос",
        "ukladka": r"прич[её]ск|укладк\w*\s+волос",
        "strizhki": r"стрижк|парикмахер",
        "boroda": r"бород|барбер",
    }
    name = facts["name"].lower()
    categories = {code for code, pattern in explicit.items() if re.search(pattern, name)}
    categories |= {names[niche] for niche in niches if niche in names}
    return next(iter(categories)) if len(categories) == 1 else "unclassified"


def _stable_vk_id(facts):
    vk_id = facts.get("owner_id")
    return vk_id if type(vk_id) is int and 0 < abs(vk_id) < 9_000_000_000_000_000_000 else None


def _wall_source(facts, today):
    # Дата берётся от того же объявления, не от открытия карточки.
    for url_key, date_key in (("post_url", "post_date"), ("last_work_url", "last_work")):
        raw = facts.get(url_key)
        if not isinstance(raw, str):
            continue
        try:
            url = urlsplit(raw)
            day = date.fromisoformat(facts.get(date_key) or "")
        except (ValueError, TypeError):
            continue
        post = url.path.strip("/")
        if (url.scheme == "https" and url.netloc in {"vk.com", "m.vk.com"} and day <= today
                and re.fullmatch(r"wall-?[1-9][0-9]{0,18}_[1-9][0-9]{0,18}", post)):
            return post, day.isoformat()
    return None


def _read_facts(raw):
    try:
        facts = json.loads(raw)
    except (ValueError, TypeError):
        return {}
    return facts if isinstance(facts, dict) else {}


def _stoplisted(connection, vk_id, facts, hash_salt):
    # Те же канонические опознаватели и формат хеша, что и у Lead Finder.
    # Хеши нужны только для локального сравнения, в Руми не передаются.
    vk = f"vk.com/id{vk_id}" if vk_id > 0 else f"vk.com/club{-vk_id}"
    identifiers = [vk, facts.get("phone")]
    marks = [sha256(f"{hash_salt}:{v.strip().lower().lstrip('@')}".encode()).hexdigest()
             for v in identifiers if isinstance(v, str) and v.strip()]
    return bool(connection.execute(
        "SELECT 1 FROM stop_list WHERE mark IN (?, ?) LIMIT 1", (marks[0], marks[-1]),
    ).fetchone())


def accumulated_batches(connection, *, hash_salt, today, stats):
    """Читаем накопитель, не меняя его и не раскрывая лидов в диагностике."""
    from app.web.cities import normalize_city

    hash_salt = hash_salt.strip()
    if not hash_salt:
        raise ValueError("Для сверки стоп-листа требуется соль Lead Finder")
    statuses = ("отказ", "удалить")
    excluded_vk = {
        _stable_vk_id(_read_facts(row[0])) for row in connection.execute(
            "SELECT facts FROM leads WHERE status IN (?, ?)", statuses
        )
    }
    excluded_vk.discard(None)
    # Без этого каждая кандидатская строка отдельно сканировала бы lead_marks по lead_id.
    stopped_leads = {r[0] for r in connection.execute(
        "SELECT lead_marks.lead_id FROM stop_list JOIN lead_marks USING (mark)"
    )}
    seen = set()
    batch = []
    rows = connection.execute(
        """SELECT id, facts, status, touches, found_at, last_touch
           FROM leads WHERE (status = 'новый' OR touches > 0) AND status NOT IN (?, ?)
           ORDER BY (touches > 0) DESC,
                    CASE WHEN json_valid(facts) THEN coalesce(nullif(json_extract(facts, '$.post_date'), ''),
                                                               nullif(json_extract(facts, '$.last_work'), ''), found_at)
                         ELSE found_at END DESC,
                    id""",
        statuses,
    )
    for lead_id, raw, status, touches, found_at, last_touch in rows:
        facts = _read_facts(raw)
        vk_id = _stable_vk_id(facts)
        if not vk_id:
            stats["нет VK"] += 1
            continue
        if (vk_id in excluded_vk or lead_id in stopped_leads
                or _stoplisted(connection, vk_id, facts, hash_salt)):
            stats["отказ или стоп-лист"] += 1
            continue
        if vk_id in seen:
            stats["дубль"] += 1
            continue
        # Не переносим запись, срок которой уже истёк, даже до очередной чистки Lead Finder.
        try:
            anchor = date.fromisoformat(last_touch or found_at)
        except (ValueError, TypeError):
            stats["нет даты нахождения"] += 1
            continue
        if (anchor + timedelta(days=182) <= today and status != "онбординг"
                and facts.get("rumi_state") not in {"зарегистрирован", "активен", "платит", "отвалился"}):
            stats["истёк срок хранения"] += 1
            continue
        source = _wall_source(facts, today)
        name = facts.get("name")
        city_value = facts.get("city")
        city = normalize_city(city_value) if isinstance(city_value, str) else None
        if (not source or not isinstance(name, str) or not 2 <= len(name.strip()) <= 120 or not city
                or re.search(r"[\x00-\x08\x0b-\x1f\x7f]", name)):
            stats["нет данных для карточки"] += 1
            continue
        # Сообщество бывает и у соло-мастера. Не называем такое сообщество салоном без признаков.
        kind = ("organization" if vk_id < 0 and
                re.search(r"салон|барбершоп|студи[яиюей]", name.lower()) else "person")
        source_post, announced = source
        batch.append({
            "kind": kind, "vk_kind": "community" if vk_id < 0 else "personal", "vk_id": abs(vk_id),
            "name": name.strip(), "city": city, "category": _auto_category(facts),
            "announced_on": announced, "description": REVIEW_DESCRIPTION, "source_post": source_post,
            "synthetic": False, "lead_finder_review": True, "lead_finder_touched": touches > 0,
        })
        seen.add(vk_id)
        stats["кандидатов с касанием" if touches else "новых кандидатов"] += 1
        if len(batch) == REVIEW_BATCH_SIZE:
            yield batch
            batch = []
    if batch:
        yield batch


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def importer(base_url):
    url = urlsplit(base_url)
    if (url.scheme != "https" or not url.hostname or url.username or url.password
            or url.path not in {"", "/"} or url.query or url.fragment):
        raise ValueError("Ожидается HTTPS-адрес Руми без пути и параметров")
    key = os.environ.get("EXTERNAL_CATALOG_IMPORT_KEY")
    if not key:
        raise ValueError("Задайте ключ импорта в окружении")
    headers = {"Content-Type": "application/json", "X-External-Import-Key": key}
    if basic := os.environ.get("RUMI_STAGE_BASIC"):
        headers["Authorization"] = "Basic " + base64.b64encode(basic.encode()).decode()
    opener = build_opener(NoRedirect())

    def send(candidates):
        request = Request(base_url.rstrip("/") + "/api/v1/external-catalog/import",
                          json.dumps(candidates, ensure_ascii=False).encode(), headers=headers)
        with opener.open(request, timeout=30) as response:
            return response.read().decode()

    return send


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="Локальный SQLite Lead Finder")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--selection", type=Path, help="JSON со списком ручного отбора")
    mode.add_argument("--accumulated", action="store_true", help="Накопленные заявки порциями до 50")
    parser.add_argument("--base-url", help="HTTPS-адрес Руми для отправки. Без него только проверка пакета.")
    args = parser.parse_args()
    sent_batches = 0
    try:
        send = importer(args.base_url) if args.base_url else None
        with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if args.selection:
                candidates = payload(db, json.loads(args.selection.read_text()))
                print(send(candidates) if send else f"Карточек готово: {len(candidates)}")
                return

            # Одна согласованная копия состояния; курсоры Lead Finder не меняются.
            db.execute("BEGIN")
            stats = Counter()
            today = datetime.now(ZoneInfo(os.environ.get("LEADS_TZ", "Asia/Tomsk"))).date()
            batches = accumulated_batches(db, hash_salt=os.environ.get("OUTREACH_HASH_SALT", ""),
                                          today=today, stats=stats)
            total = 0
            for batch in batches:
                total += len(batch)
                if send:
                    result = json.loads(send(batch))
                    sent_batches += 1
                    if not isinstance(result, list) or len(result) != len(batch):
                        raise ValueError("Количество результатов не совпало с отправленным пакетом")
                    for row in result:
                        status = row.get("result") if isinstance(row, dict) else None
                        labels = {"created": "создано в Руми", "updated": "обновлено в Руми",
                                  "unchanged": "без изменений в Руми"}
                        stats[labels.get(status, "другой исход Руми")] += 1
            print(f"Кандидатов: {total}; передано пакетов: {sent_batches}")
            for reason, count in sorted(stats.items()):
                print(f"{reason}: {count}")
    except URLError as error:
        sys.exit(f"Руми не принял пакет. Код HTTP: {getattr(error, 'code', 'нет ответа')}; "
                 f"до сбоя передано пакетов: {sent_batches}")
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
        sys.exit("Проверьте локальную базу, список отбора, объявление ВКонтакте и настройки импорта. "
                 f"До сбоя передано пакетов: {sent_batches}")


if __name__ == "__main__":
    main()
