from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
from starlette.applications import Starlette
from starlette.responses import HTMLResponse
from starlette.routing import Route

from app.core.middleware import SecurityHeadersMiddleware
from app.services import external_catalog_gallery as gallery
from app.web.pages.external_profile import render_external_profile


SOURCE = "https://vk.com/wall-234_7"
TARGET = "https://vk.com/photo101_17"
IMAGE = "https://sun.example.userapi.com/work.jpg?quality=90"


def attachment(index=17, *, image=IMAGE, private=False):
    return {"type": "photo", "photo": {
        "owner_id": 101, "id": index, "is_private": private,
        "sizes": [{"width": 1000, "url": "https://userapi.com.example.test/no"},
                  {"width": 400, "url": image}],
    }}


@pytest.mark.asyncio
async def test_vk_reference_fetches_only_metadata_and_keeps_canonical_targets():
    seen = []

    def handle(request):
        seen.append((request.method, request.url.host))
        if request.url.path.endswith("groups.getById"):
            return httpx.Response(200, json={"response": {"groups": [{"id": 234, "is_closed": 0}]}})
        assert request.url.path.endswith("wall.getById")
        return httpx.Response(200, json={"response": {"items": [{
            "owner_id": -234, "id": 7, "from_id": 101, "post_type": "post",
            "attachments": [attachment(image=IMAGE + "&access_token=hidden"),
                            attachment(index=None, image="https://sun.example.vk-cdn.net/another.jpg"),
                            attachment(index=18), attachment(index=19, private=True)],
        }]}})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as http:
        assert await gallery.vk_gallery_references(http, SOURCE, "personal", 101, "test") == [
            (IMAGE, TARGET), ("https://sun.example.vk-cdn.net/another.jpg", SOURCE),
        ]
        assert seen == [("POST", "api.vk.com")] * 2
        seen.clear()
        assert await gallery.vk_gallery_references(http, SOURCE, "personal", 102, "test") == []
        assert seen == [("POST", "api.vk.com")] * 2


@pytest.mark.asyncio
async def test_new_review_saves_url_pair_without_jpeg(monkeypatch):
    # Другие тесты перезагружают модуль конфига; патчим объект, который читает галерея.
    monkeypatch.setattr(gallery.settings, "EXTERNAL_CATALOG_VK_WALL_TOKEN", "test")
    card = SimpleNamespace(lead_finder_review=True, id=1, synthetic=False, status="draft",
                           source_url=SOURCE, version=1, vk_kind="personal", vk_id=101)
    fetch = AsyncMock(return_value=[(IMAGE, TARGET)])
    monkeypatch.setattr(gallery, "vk_gallery_references", fetch)
    monkeypatch.setattr(gallery, "vk_gallery", AsyncMock(side_effect=AssertionError("VK image GET")))
    monkeypatch.setattr(gallery.catalog, "get_card", AsyncMock(return_value=card))
    monkeypatch.setattr(gallery.catalog, "audit", lambda *args: None)
    saved = []
    db = SimpleNamespace(scalar=AsyncMock(return_value=False), flush=AsyncMock(),
                         add_all=lambda rows: saved.extend(rows))
    assert await gallery.ensure_vk_gallery(db, card)
    assert len(saved) == 1
    assert (saved[0].jpeg, saved[0].vk_image_url, saved[0].vk_target_url, saved[0].state) == (
        None, IMAGE, TARGET, "candidate",
    )


def test_gallery_directs_vk_tiles_to_source_only_after_approval():
    valid = SimpleNamespace(id=1, position=1, state="candidate", vk_image_url=IMAGE, vk_target_url=TARGET)
    invalid = SimpleNamespace(id=2, position=2, state="approved", vk_image_url=IMAGE,
                              vk_target_url="https://vk.com.example.test/photo101_17")
    legacy = SimpleNamespace(id=3, position=3, state="approved", vk_image_url=None, vk_target_url=None)
    card = SimpleNamespace(id=9, name="Тестовый мастер", kind="person", owner_id=None, status="published",
                           city="Томск", category="strizhki", description="Описание", synthetic=True)
    public = render_external_profile(card, None, [valid, invalid, legacy], has_cover=False)
    assert IMAGE not in public and TARGET not in public and "vk.com.example.test" not in public
    assert 'href="/external/9/gallery/3"' in public  # старые ручные публикации работают как прежде
    preview = render_external_profile(card, None, [valid], has_cover=False, preview=True)
    assert f'href="{TARGET}"' in preview and f'src="{IMAGE}"' in preview
    assert 'referrerpolicy="no-referrer"' in preview and "data-lightbox-src" not in preview
    valid.state = "approved"
    published = render_external_profile(card, None, [valid], has_cover=False, preview_tools="PRIVATE EDIT")
    assert f'href="{TARGET}"' in published and f'src="{IMAGE}"' in published
    assert "PRIVATE EDIT" not in published
    preview = render_external_profile(card, None, [], has_cover=False, preview=True, preview_tools="PRIVATE EDIT")
    assert "PRIVATE EDIT" in preview
    card.lead_finder_review, card.source_url = True, SOURCE
    published = render_external_profile(card, None, [legacy], has_cover=False)
    assert f'href="{SOURCE}"' in published and 'src="/external/9/gallery/3"' in published


@pytest.mark.asyncio
async def test_gallery_csp_adds_vk_image_domains_only_on_profile_pages():
    async def page(request):
        return HTMLResponse("<html></html>")

    paths = ("/external/9", "/external/moderation/9/preview", "/external/9/source", "/salons")
    app = Starlette(routes=[Route(path, page) for path in paths])
    app.add_middleware(SecurityHeadersMiddleware)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        for index, path in enumerate(paths):
            res = await client.get(path)
            img_src = next(d.strip() for d in res.headers["content-security-policy"].split(";")
                           if d.strip().startswith("img-src "))
            assert ("https://*.userapi.com" in img_src) == (index < 2)
            assert "connect-src 'self'" in res.headers["content-security-policy"]


@pytest.mark.asyncio
async def test_vk_access_key_requires_anonymous_image_and_never_relaxes_other_private_flags():
    checks = []
    items = [attachment(index=17, image=IMAGE + "&access_key=hidden"),
             attachment(index=18, image="https://sun.example.userapi.com/missing.jpg"),
             attachment(index=19, image="https://sun.example.userapi.com/redirect.jpg"),
             attachment(index=20, private=True, image="https://sun.example.userapi.com/private.jpg")]
    for item in items:
        item["photo"]["access_key"] = "never-forward-this"
    post = {"owner_id": -234, "id": 7, "from_id": 101, "post_type": "post", "attachments": items}

    def handle(request):
        if request.url.path.endswith("groups.getById"):
            return httpx.Response(200, json={"response": {"groups": [{"id": 234, "is_closed": 0}]}})
        if request.url.path.endswith("wall.getById"):
            return httpx.Response(200, json={"response": {"items": [post]}})
        checks.append(request.url.path)
        assert request.method == "GET" and request.headers["range"] == "bytes=0-31"
        assert not {"authorization", "cookie", "referer"}.intersection(request.headers)
        assert "access_key" not in request.url.params
        if request.url.path == "/work.jpg":
            return httpx.Response(206, headers={"content-type": "image/jpeg"})
        if request.url.path == "/redirect.jpg":
            return httpx.Response(302, headers={"location": "https://outside.invalid/private"})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle),
                                 cookies={"session": "never-send"}) as http:
        assert await gallery.vk_gallery_references(http, SOURCE, "personal", 101, "test") == [(IMAGE, TARGET)]
        assert set(checks) == {"/work.jpg", "/missing.jpg", "/redirect.jpg"}
        checks.clear()
        post["access_key"] = "private-post"
        assert await gallery.vk_gallery_references(http, SOURCE, "personal", 101, "test") == []
        assert not checks
