from uuid import uuid4

from sqlalchemy import select

from app.core.security import create_access_token
from app.models.models import User, UserRole
from app.models.sport import SportGymMember, SportOrganization, SportReview

async def _owner_panel(client, db_session):
    suffix = uuid4().hex[:8]
    slug = f"reviews-workspace-{suffix}"
    async with db_session() as db:
        organization = SportOrganization(slug=slug, name="Синтетический клуб", city="Томск")
        owner = User(phone=f"+7999{suffix[:6]}00", full_name="Синтетический владелец", role=UserRole.CLIENT,
                     hashed_password="unused")
        db.add_all([organization, owner])
        await db.flush()
        organization.creator_id = owner.id
        db.add(SportGymMember(
            organization_id=organization.id,
            user_id=owner.id,
            role="owner",
            is_creator=True,
        ))
        organization_id = organization.id
        owner_id = owner.id
        await db.commit()
    client.cookies.set("access_token", create_access_token(owner_id))
    return f"/api/v1/sport/organizations/{slug}", organization_id


async def _review(db_session, organization_id, *, answer=None):
    async with db_session() as db:
        suffix = uuid4().hex[:6]
        client = User(phone=f"+7999{suffix}01", full_name="Синтетический клиент", role=UserRole.CLIENT,
                      hashed_password="unused")
        db.add(client)
        await db.flush()
        review = SportReview(
            organization_id=organization_id,
            client_id=client.id,
            rating=5,
            comment="Синтетический отзыв для проверки списка.",
            admin_response=answer,
            is_published=True,
        )
        db.add(review)
        await db.commit()
        return review.id


async def test_reviews_workspace_lists_and_saves_existing_reply(client, db_session):
    base, organization_id = await _owner_panel(client, db_session)
    review_id = await _review(db_session, organization_id)

    listed = await client.get(f"{base}/reviews")
    assert listed.status_code == 200
    rows = listed.json()
    assert len(rows) == 1
    assert {key: rows[0][key] for key in ("id", "author", "rating", "comment", "admin_response")} == {
        "id": review_id,
        "author": "Синтетический клиент",
        "rating": 5,
        "comment": "Синтетический отзыв для проверки списка.",
        "admin_response": None,
    }

    saved = await client.post(f"{base}/reviews/{review_id}/reply", json={"admin_response": "Спасибо за отзыв."})
    assert saved.status_code == 200
    assert saved.json()["admin_response"] == "Спасибо за отзыв."
    refreshed = await client.get(f"{base}/reviews")
    assert refreshed.json()[0]["admin_response"] == "Спасибо за отзыв."


async def test_reviews_workspace_denies_reply_without_manage_reviews(client, db_session):
    base, organization_id = await _owner_panel(client, db_session)
    review_id = await _review(db_session, organization_id, answer="Существующий ответ.")
    owner_token = client.cookies.get("access_token")

    async with db_session() as db:
        organization = await db.get(SportOrganization, organization_id)
        suffix = uuid4().hex[:6]
        user = User(phone=f"+7999{suffix}02", full_name="Сотрудник без права", role=UserRole.CLIENT,
                    hashed_password="unused")
        db.add(user)
        await db.flush()
        db.add(SportGymMember(
            organization_id=organization.id,
            user_id=user.id,
            role="admin",
            permissions={"manage_reviews": False},
        ))
        user_id = user.id
        await db.commit()

    client.cookies.set("access_token", create_access_token(user_id))
    denied = await client.post(f"{base}/reviews/{review_id}/reply", json={"admin_response": "Недопустимый ответ."})
    assert denied.status_code == 403
    async with db_session() as db:
        review = await db.scalar(select(SportReview).where(SportReview.id == review_id))
        assert review.admin_response == "Существующий ответ."

    client.cookies.set("access_token", owner_token)
