"""Страницы нормативных документов.

Документы должны открываться текстом по свободному адресу — ч.2 ст.18.1
152-ФЗ требует свободного доступа к Политике, и на практике это значит
живую страницу, а не файл на скачивание.
"""
import pytest

from app.web.pages.legal import DOCUMENTS, LEGAL_VERSION, LEGAL_VERSION_HUMAN


@pytest.mark.parametrize("slug", sorted(DOCUMENTS))
async def test_document_page_opens(client, slug):
    r = await client.get(f"/{slug}")
    assert r.status_code == 200, slug
    assert DOCUMENTS[slug]["title"] in r.text
    # У документа может быть своя дата редакции (её правили отдельно от
    # остальных), тогда общая LEGAL_VERSION_HUMAN на странице и не должна быть.
    assert DOCUMENTS[slug].get("version_human", LEGAL_VERSION_HUMAN) in r.text


def test_all_documents_have_a_file():
    """Запись в DOCUMENTS без файла = 500 на живой странице."""
    import pathlib

    legal_dir = pathlib.Path("app/web/legal")
    for slug, doc in DOCUMENTS.items():
        assert (legal_dir / doc["file"]).exists(), slug


def test_revision_date_matches_the_address_update():
    """Дата уходит в журнал согласий вместе с отметкой пользователя, поэтому
    расхождение с текстом документов не косметическое: потом не докажешь, с
    какой редакцией человек согласился."""
    assert LEGAL_VERSION == "2026-12-01"
    assert LEGAL_VERSION_HUMAN == "1 декабря 2026"


@pytest.mark.parametrize("slug", ["offer", "license", "cookies"])
async def test_new_documents_carry_their_substance(client, slug):
    """Не пустая страница-заглушка: проверяем реквизиты и ключевой раздел."""
    r = await client.get(f"/{slug}")
    assert "1267000004370" in r.text, "ОГРН оператора"
    assert "7000036144" in r.text, "ИНН оператора"


async def test_cookie_policy_points_to_itself_not_to_tariffs():
    """В исходном тексте адрес самой Политики и ссылка на Политику ПДн вели
    на /tariffs — очевидная опечатка, из-за которой документ ссылался на
    страницу с ценами."""
    import pathlib

    text = pathlib.Path("app/web/legal/cookies.html").read_text(encoding="utf-8")
    assert "rrumi.ru/tariffs" not in text
    assert "/cookies" in text
    assert "/privacy" in text


async def test_documents_listed_in_footer(client):
    r = await client.get("/")
    for slug in ("terms", "privacy", "consent", "offer", "license", "cookies"):
        assert f'href="/{slug}"' in r.text, slug


async def test_legal_index_lists_every_document(client):
    """Политика ПДн в пп. 1.4 и 10.2 называет /legal адресом своего размещения
    — страница обязана существовать и вести на все документы."""
    r = await client.get("/legal")
    assert r.status_code == 200
    for slug in DOCUMENTS:
        assert f'href="/{slug}"' in r.text, slug


async def test_privacy_uses_the_new_wording(client):
    """Политику заменили на редакцию юриста — проверяем по опорным местам,
    что на сайте лежит именно она, а не прежний текст."""
    r = await client.get("/privacy")
    assert r.status_code == 200
    assert "Закон № 152-ФЗ" in r.text
    assert "Оператор направляет в уполномоченный орган" in r.text
    # незаполненную заглушку даты из файла юриста на сайт не тащим
    assert "Дата публикации" not in r.text
    assert "20__" not in r.text


@pytest.mark.parametrize("prefix", ["/", "/sport/legal/"])
async def test_business_documents_link_to_processing_terms(client, prefix):
    for slug in ("license", "privacy"):
        page = await client.get(f"{prefix}{slug}")
        assert page.status_code == 200
        body = page.text.split('<div class="legal-body">', 1)[1].split("</div>", 1)[0]
        assert f'href="{prefix}processing"' in body
        assert "редакция 2" in page.text

    appendix = await client.get(f"{prefix}processing")
    assert appendix.status_code == 200
    assert "редакция 1" in appendix.text
    assert "Состав данных, цели и операции" in appendix.text
