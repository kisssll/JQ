from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.core.config import settings
from app.services import external_catalog_operator_notice as notice


def card(**overrides):
    values = {"id": 91, "vk_kind": "personal", "vk_id": 25, "status": "published", "synthetic": False}
    return SimpleNamespace(**(values | overrides))


def test_published_notice_uses_current_host_and_stable_vk_recipient(monkeypatch):
    monkeypatch.setattr(settings, "BEAUTY_HOST", "staging.201-24-60-247.sslip.io")
    published = card()
    assert notice.contact_url(published) == "https://vk.com/id25"
    assert notice.contact_url(card(vk_kind="community")) == "https://vk.com/club25"
    assert notice.screenshot_url(published) == "https://staging.201-24-60-247.sslip.io/external/91/share-image"
    message = notice.notice_text(published)
    assert "https://staging.201-24-60-247.sslip.io/external/91" in message
    assert "снять анкету" in message
    assert len(message) <= 256


def test_synthetic_notice_does_not_send_operator_to_vk():
    published = card(synthetic=True)
    assert notice.contact_url(published) is None
    assert notice.notice_text(published).startswith("Учебный пример. Никому не отправлять.")


@pytest.mark.parametrize("status", ["draft", "skipped", "hidden", "removed"])
def test_materials_require_currently_published_card(status):
    unpublished = card(status=status)
    for operation in (notice.notice_text, notice.render_notice_capture):
        with pytest.raises(HTTPException) as exc:
            operation(unpublished)
        assert exc.value.status_code == 404


def test_capture_page_has_only_same_origin_card_and_no_analytics(monkeypatch):
    monkeypatch.setattr(settings, "YANDEX_METRIKA_ID", "123")
    response = notice.render_notice_capture(card())
    markup = response.body.decode("utf-8")
    assert response.headers["Cache-Control"] == "private, no-store"
    assert response.headers["Referrer-Policy"] == "no-referrer"
    assert 'data-external-capture="/external/91"' in markup
    assert 'download="rumi-91.png"' in markup
    assert "/static/dist/external-capture.js" in markup
    assert "ym-counter" not in markup
    assert "vk.com" not in markup
