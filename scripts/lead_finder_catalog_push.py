"""Передать в Руми выбранные карточки ВКонтакте из локальной базы Lead Finder."""

import argparse
import base64
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from datetime import date
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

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


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True, help="Локальный SQLite Lead Finder")
    parser.add_argument("--selection", type=Path, required=True, help="JSON со списком ручного отбора")
    parser.add_argument("--base-url", help="HTTPS-адрес Руми для отправки. Без него проверяется только пакет.")
    args = parser.parse_args()
    try:
        with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            candidates = payload(db, json.loads(args.selection.read_text()))
        if not args.base_url:
            print(f"Карточек готово: {len(candidates)}")
            return
        url = urlsplit(args.base_url)
        if url.scheme != "https" or not url.hostname or url.username or url.password or url.path not in {"", "/"} or url.query or url.fragment:
            raise ValueError("Ожидается HTTPS-адрес Руми без пути и параметров")
        key = os.environ.get("EXTERNAL_CATALOG_IMPORT_KEY")
        if not key:
            raise ValueError("Задайте ключ импорта в окружении")
        headers = {"Content-Type": "application/json", "X-External-Import-Key": key}
        if basic := os.environ.get("RUMI_STAGE_BASIC"):
            headers["Authorization"] = "Basic " + base64.b64encode(basic.encode()).decode()
        request = Request(args.base_url.rstrip("/") + "/api/v1/external-catalog/import",
                          json.dumps(candidates, ensure_ascii=False).encode(), headers=headers)
        with build_opener(NoRedirect()).open(request, timeout=30) as response:
            print(response.read().decode())
    except URLError as error:
        sys.exit(f"Руми не принял пакет. Код HTTP: {getattr(error, 'code', 'нет ответа')}")
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error):
        sys.exit("Проверьте локальную базу, список отбора, объявление ВКонтакте и настройки импорта")


if __name__ == "__main__":
    main()
