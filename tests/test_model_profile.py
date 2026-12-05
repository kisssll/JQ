from io import BytesIO

from PIL import Image

from app.core.security import get_password_hash
from app.models.models import ModelModerationStatus, User, UserRole


async def test_active_model_updates_profile_and_photo_and_returns_after_login(client, db_session):
    phone = "+79995614010"
    async with db_session() as db:
        user = User(phone=phone, full_name="Модель Тестовая", role=UserRole.CLIENT,
                    hashed_password=get_password_hash("Testpass1"), is_model=True,
                    model_moderation_status=ModelModerationStatus.APPROVED,
                    model_bio="Прежняя анкета", model_looking_for="Старинная категория")
        db.add(user)
        await db.commit()
        user_id = user.id

    async def login_for(path):
        redirect = await client.get(path)
        assert redirect.headers["location"] == f"/login?redirect={path}"
        form = await client.get(redirect.headers["location"])
        assert f'name="redirect" value="{path}"' in form.text
        logged_in = await client.post("/api/v1/auth/login-web", data={
            "phone": phone, "password": "Testpass1", "redirect": path,
        })
        assert logged_in.headers["location"] == path
        return await client.get(path)

    dashboard = await login_for("/model/dashboard")
    assert 'href="/model/join"' in dashboard.text and "Редактировать профиль" in dashboard.text
    editor = await client.get("/model/join")
    assert "Прежняя анкета" in editor.text and "Старинная категория" in editor.text

    form_data = {"bio": "Сохранённая анкета", "looking_for": "Маникюр"}
    upload = BytesIO()
    Image.new("RGB", (36, 36), "purple").save(upload, "PNG")
    saved = await client.post("/api/v1/model-matching/profile", data=form_data, files={
        "photo": ("portrait.png", upload.getvalue(), "image/png"),
    })
    assert saved.status_code == 200, saved.text
    photo_url = saved.json()["model_photo_url"]
    assert photo_url.startswith("/uploads/models/")
    assert (await client.get(photo_url)).status_code == 200
    assert photo_url in (await client.get("/model/dashboard")).text

    invalid = await client.post("/api/v1/model-matching/profile", data={"bio": "Не сохранять"}, files={
        "photo": ("not-image.png", b"invalid", "image/png"),
    })
    assert invalid.status_code == 400
    assert "не является изображением" in invalid.json()["detail"]

    await client.get("/logout")
    editor = await login_for("/model/join")
    assert photo_url in editor.text and "Фото сохранено" in editor.text
    assert "Сохранённая анкета" in editor.text and "Маникюр" in editor.text
    async with db_session() as db:
        user = await db.get(User, user_id)
        assert user.model_bio == form_data["bio"]
        assert user.model_looking_for == form_data["looking_for"]
        assert user.model_photo_url == photo_url
        assert user.model_moderation_status == ModelModerationStatus.APPROVED
