# app/web/views.py
from app.web.components.escaping import e
from app.web.pages.sport_business import SPARTA_WORKSPACE
import html
from urllib.parse import quote
from fastapi import APIRouter, Request, Depends, Form
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy import select
from app.db.session import get_db
from app.core.config import settings
from app.services.live_accounts import live_master, salon_has_live_owner
from app.models.models import Salon, User, Master, Service as ServiceModel
from app.web.directions import logout
from app.services.subscription import booking_access_clause
from app.services.price import format_service_price
from app.web.pages.home import render_home_page
from app.web.pages.login import render_login_page         
from app.web.registration import page_response as register_page_response
from app.web.pages.model_landing import render_model_landing_page
from app.web.pages.model_join import render_model_join_page
from app.web.pages.about import render_about_page
from app.web.pages.legal import render_legal_index, render_legal_page
from app.web.pages.business_landing import render_business_landing_page
from app.web.pages.business.tbank_partner import (
    render_tbank_rko_page, render_tbank_registration_page, render_tbank_credit_page,
)
from app.web.components.header import render_header
from app.web.components.footer import render_footer
from app.web.components.styles import get_base_styles
from app.web.auth import get_current_user_from_cookie
from app.web.components.icons import (
    ICON_BUILDING2,
    ICON_CALENDAR_DAYS,
    ICON_CAMERA,
    ICON_CLOCK,
    ICON_HOUSE,
    ICON_MONEY,
    ICON_REFRESH,
    ICON_SCISSORS,
)


router = APIRouter()


@router.get("/sport", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/", response_class=HTMLResponse, include_in_schema=False)
async def sport_home_page(request: Request, db: AsyncSession = Depends(get_db)):
    user = await get_current_user_from_cookie(request, db)
    from app.web.pages.sport_home import render_sport_home_page

    return HTMLResponse(content=render_sport_home_page(user))


@router.get("/first-login", response_class=HTMLResponse, include_in_schema=False)
async def first_login_page(request: Request, db: AsyncSession = Depends(get_db)):
    from app.web.auth import get_admin_onboarding_user

    user = await get_admin_onboarding_user(request, db)
    if not user:
        return RedirectResponse(url="/login", status_code=302)
    if user.admin_onboarding_step == "messengers" and (user.tg_chat_id or user.max_chat_id):
        user.admin_onboarding_step = None
        await db.commit()
        return RedirectResponse(url="/profile", status_code=302)
    from app.web.pages.first_login import render_first_login_page

    response = HTMLResponse(
        content=render_first_login_page(user, request.query_params.get("error", "")),
        headers={"Cache-Control": "no-store", "Referrer-Policy": "same-origin"},
    )
    return response


@router.get("/sport/login", response_class=HTMLResponse, include_in_schema=False)
async def sport_login_page(request: Request):
    return HTMLResponse(content=render_login_page(request))


@router.get("/sport/register", response_class=HTMLResponse, include_in_schema=False)
async def sport_register_page(request: Request):
    return register_page_response(request)


@router.get("/sport/logout", response_class=HTMLResponse, include_in_schema=False)
async def sport_logout_page(request: Request):
    target = "/sport/sparta" if request.query_params.get("club") == "sparta" else "/sport/"
    return await logout(request, target)


@router.get("/sport/forgot-password", response_class=HTMLResponse, include_in_schema=False)
async def sport_forgot_password_page(request: Request):
    from app.web.pages.password_reset import render_forgot_password_page

    return HTMLResponse(content=render_forgot_password_page(request))


@router.get("/sport/reset-password", response_class=HTMLResponse, include_in_schema=False)
async def sport_reset_password_page(request: Request):
    from app.web.pages.password_reset import render_reset_password_page

    return HTMLResponse(content=render_reset_password_page(request))


@router.get("/sport/legal", response_class=HTMLResponse, include_in_schema=False)
async def sport_legal_index_page(request: Request, db: AsyncSession = Depends(get_db)):
    from app.web.pages.legal import render_legal_index

    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_legal_index(user, sport=True))


@router.get("/sport/legal/{slug}", response_class=HTMLResponse, include_in_schema=False)
async def sport_legal_page(
    slug: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    from app.web.pages.legal import DOCUMENTS, render_legal_page

    if slug not in DOCUMENTS:
        return HTMLResponse(
            content=render_status_page(
                404, "Страница не найдена", "Такого документа нет.", sport=True,
            ),
            status_code=404,
        )
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_legal_page(slug, user, sport=True))


@router.get("/sport/clubs", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/clubs/", response_class=HTMLResponse, include_in_schema=False)
async def gyms_page(request: Request, db: AsyncSession = Depends(get_db)):
    user = await get_current_user_from_cookie(request, db)
    from app.web.pages.gyms import parse_gym_query, render_gyms_page

    query = parse_gym_query(
        request, default_city=(getattr(user, "city", "") or "")
    )
    partial = request.query_params.get("partial") == "1"
    return HTMLResponse(content=await render_gyms_page(
        db,
        user,
        query,
        partial,
        current_page="sport_clubs",
        catalog_path="/sport/clubs",
    ))


@router.get("/sport/business", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/business/features", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/business/pricing", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/business/partners", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/business/faq", response_class=HTMLResponse, include_in_schema=False)
async def sport_business_page(
    request: Request,
    submitted: str = "",
    module: str = "",
    estimate: str = "",
    db: AsyncSession = Depends(get_db),
):
    from app.models.sport import SportOrderRequest
    from app.web.pages.sport_business_public import render_sport_business_page

    user = await get_current_user_from_cookie(request, db)
    page = request.url.path.rsplit("/", 1)[-1]
    if page != "business":
        return HTMLResponse(content=render_sport_business_page(user, page=page, module=module, estimate=estimate))

    # Параметр сам по себе не подтверждает заявку. Проверяем запись текущего пользователя.
    received = False
    if user and submitted.isascii() and submitted.isdecimal() and len(submitted) <= 10:
        request_id = int(submitted)
        if 0 < request_id <= 2_147_483_647:
            received = (await db.scalar(
                select(SportOrderRequest.id).where(
                    SportOrderRequest.id == request_id, SportOrderRequest.applicant_id == user.id,
                )
            )) is not None
    response = HTMLResponse(content=render_sport_business_page(user, success=received))
    if submitted:
        response.headers["Cache-Control"] = "private, no-store"
    return response


@router.get("/sport/business/demo", response_class=HTMLResponse, include_in_schema=False)
async def sport_business_demo():
    from app.web.pages.sport_business import render_sport_business_demo
    return HTMLResponse(content=render_sport_business_demo())


@router.get("/sport/business/register-gym", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/register-gym", response_class=HTMLResponse, include_in_schema=False)
async def register_gym_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Анкета регистрации спортивного клуба / зала."""
    from app.web.pages.register_gym import render_register_gym_page

    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/sport/login?redirect=/sport/business/register-gym", status_code=302)
    return HTMLResponse(content=render_register_gym_page(user))


@router.get("/sport/tariffs", response_class=HTMLResponse, include_in_schema=False)
async def sport_tariffs_page(request: Request, tab: str = "plans", db: AsyncSession = Depends(get_db)):
    from app.web.pages.sport_tariffs import render_sport_tariffs_page

    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_sport_tariffs_page(user, tab=tab))


@router.get("/sport/about", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/about/", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/manifest", response_class=HTMLResponse, include_in_schema=False)
async def sport_about_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Страница «Манифест» Руми Спорт."""
    user = await get_current_user_from_cookie(request, db)
    from app.web.pages.sport_about import render_sport_about_page
    return HTMLResponse(content=render_sport_about_page(user))


@router.get("/sport/profile", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/profile/", response_class=HTMLResponse, include_in_schema=False)
async def sport_profile_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Мой профиль в контексте Руми Спорт."""
    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/sport/login?redirect=/sport/profile", status_code=302)
    return await profile_page(request, db)


async def _sport_profile_clubs(db, user):
    from app.models.sport import SportCoach, SportGymMember, SportOrganization

    memberships = (await db.execute(select(SportOrganization.slug, SportOrganization.name, SportGymMember.role)
        .join(SportGymMember, SportGymMember.organization_id == SportOrganization.id)
        .where(SportGymMember.user_id == user.id, SportGymMember.is_active.is_(True),
               SportOrganization.order_access()))).all()
    coaching = (await db.execute(select(SportOrganization.slug, SportOrganization.name)
        .join(SportCoach, SportCoach.organization_id == SportOrganization.id)
        .where(SportCoach.user_id == user.id, SportCoach.is_active.is_(True), SportOrganization.order_access()))).all()
    roles = {"owner": "Владелец", "manager": "Управляющий", "admin": "Администратор"}
    clubs = [(slug, name, roles.get(role, role)) for slug, name, role in memberships]
    clubs.extend((slug, name, "Тренер") for slug, name in coaching if slug not in {item[0] for item in clubs})
    return clubs


@router.post("/sport/profile", include_in_schema=False)
async def sport_profile_save(request: Request, full_name: str = Form(""), db: AsyncSession = Depends(get_db)):
    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse("/sport/login?redirect=/sport/profile", status_code=303)
    from app.api.v1.endpoints.users import clean_full_name
    name = clean_full_name(full_name)
    if name is None:
        return RedirectResponse("/sport/profile?error=bad_name", status_code=303)
    user.full_name = name
    await db.commit()
    return RedirectResponse("/sport/profile?success=updated", status_code=303)


_SPORT_CLUB_PUBLIC_PAGES = {"gyms", "coaches", "disciplines", "schedule", "prices", "gallery", "documents"}


async def _sport_club_panel_access(db: AsyncSession, club, user) -> bool:
    if user is None:
        return False
    from app.models.sport import SportCoach, SportGymMember

    member_id = await db.scalar(select(SportGymMember.id).where(
        SportGymMember.organization_id == club.id,
        SportGymMember.user_id == user.id,
        SportGymMember.is_active.is_(True),
    ))
    if member_id is not None:
        return True
    coach_id = await db.scalar(select(SportCoach.id).where(
        SportCoach.organization_id == club.id,
        SportCoach.user_id == user.id,
        SportCoach.is_active.is_(True),
    ))
    return coach_id is not None


def _sport_club_cabinet_location(request: Request, slug: str) -> str:
    from urllib.parse import urlencode

    inputs = request.query_params
    params = {} if slug == "sparta" else {"club": slug}
    source = inputs.get("from")
    if source in _SPORT_CLUB_PUBLIC_PAGES:
        params["from"] = source
    if source == "schedule" and 0 < len(inputs.get("coach", "")) <= 160:
        params["coach"] = inputs["coach"]
    if 0 < len(inputs.get("tariff", "")) <= 64:
        params["tariff"] = inputs["tariff"]
    booking = inputs.get("booking", "")
    if 0 < len(booking) <= 10 and booking.isascii() and booking.isdecimal():
        params["booking"] = booking
    if slug == "sparta" and inputs.get("section") in {"profile", "athletes", "training", "payment"}:
        params["section"] = inputs["section"]
    path = "/sport/sparta/account" if slug == "sparta" else "/sport/bookings"
    return f"{path}?{urlencode(params)}" if params else path


async def _render_sport_club_cabinet(request: Request, db: AsyncSession, club, user):
    from urllib.parse import quote, urlencode

    from app.services.sport_clock import sport_club_timezone
    from app.web.pages.sport import render_sport_gym_template

    if not user:
        location = _sport_club_cabinet_location(request, club.slug)
        return RedirectResponse("/sport/login?redirect=" + quote(location, safe=""), status_code=302)
    source = request.query_params.get("from")
    if source == "documents" and not any(doc.get("published", True) for doc in club.site_documents or []):
        source = None
    back = f"/sport/{club.slug}" + (f"/{source}" if source in _SPORT_CLUB_PUBLIC_PAGES else "")
    coach = request.query_params.get("coach", "")
    if source == "schedule" and 0 < len(coach) <= 160:
        back += "?" + urlencode({"coach": coach})
    return HTMLResponse(render_sport_gym_template(
        slug=club.slug, name=club.name, city=club.city, logo_url=club.logo_url,
        authenticated=True, timezone=sport_club_timezone(club).key, cabinet_return=back,
        can_open_panel=await _sport_club_panel_access(db, club, user),
    ), headers={"Cache-Control": "private, no-store"})


@router.get("/sport/bookings", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/bookings/", response_class=HTMLResponse, include_in_schema=False)
async def sport_bookings_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Мои записи в контексте Руми Спорт."""
    user = await get_current_user_from_cookie(request, db)
    slug = request.query_params.get("club", "")
    if slug and len(slug) <= 80:
        from app.models.sport import SportOrganization

        club = await db.scalar(select(SportOrganization).where(
            SportOrganization.slug == slug, SportOrganization.is_published.is_(True), SportOrganization.order_access(),
        ))
        if club:
            if club.slug == "sparta":
                return RedirectResponse(_sport_club_cabinet_location(request, slug), status_code=302)
            return await _render_sport_club_cabinet(request, db, club, user)
    if not user:
        return RedirectResponse(url="/sport/login?redirect=/sport/bookings", status_code=302)
    from app.web.pages.bookings import render_bookings_page
    notice = request.query_params.get("notice") or ""
    return HTMLResponse(content=await render_bookings_page(db, user, notice=notice, sport=True))


@router.get("/sport/favorites", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/favorites/", response_class=HTMLResponse, include_in_schema=False)
async def sport_favorites_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Избранное в контексте Руми Спорт."""
    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/sport/login?redirect=/sport/favorites", status_code=302)
    from app.web.pages.favorites import render_favorites_page
    notice = request.query_params.get("notice") or ""
    return HTMLResponse(content=await render_favorites_page(db, user, notice=notice, sport=True))


@router.get("/sport/admin", include_in_schema=False)
@router.get("/sport/admin/", include_in_schema=False)
async def sport_admin_redirect():
    """Единая админка: перенаправляет в общую панель модератора."""
    return RedirectResponse(url="/admin", status_code=302)


@router.get("/sport/business/dashboard", response_class=HTMLResponse, include_in_schema=False)
async def sport_business_dashboard_page(
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    from app.models.sport import SportCoach, SportGymMember, SportOrganization
    from app.web.pages.sport_business import render_sport_business_dashboard_page, sport_club_admin_path

    user = await get_current_user_from_cookie(request, db)
    if user is None:
        return RedirectResponse(
            "/sport/login?redirect=%2Fsport%2Fbusiness%2Fdashboard",
            status_code=302,
        )
    memberships = (await db.execute(
        select(SportGymMember, SportOrganization)
        .join(SportOrganization, SportOrganization.id == SportGymMember.organization_id)
        .where(
            SportOrganization.order_access(),
            SportGymMember.user_id == user.id,
            SportGymMember.is_active.is_(True),
        )
        .order_by(SportOrganization.created_at.desc())
    )).all()
    organizations_by_id = {
        organization.id: (organization, membership.role)
        for membership, organization in memberships
    }
    coaches = (await db.execute(
        select(SportCoach, SportOrganization)
        .join(SportOrganization, SportOrganization.id == SportCoach.organization_id)
        .where(
            SportOrganization.order_access(),
            SportCoach.user_id == user.id,
            SportCoach.is_active.is_(True),
        )
        .order_by(SportOrganization.created_at.desc())
    )).all()
    for _, organization in coaches:
        organizations_by_id.setdefault(organization.id, (organization, "trainer"))
    if len(organizations_by_id) == 1:
        organization, _ = next(iter(organizations_by_id.values()))
        if organization.slug != "sparta" or request.query_params.get("clubs") != "1":
            return RedirectResponse(sport_club_admin_path(organization.slug), status_code=303)
    return HTMLResponse(content=render_sport_business_dashboard_page(
        user, list(organizations_by_id.values())
    ))


@router.get("/sport/sparta/admin", include_in_schema=False)
@router.get("/sport/sparta/admin/", include_in_schema=False)
async def old_sparta_admin(request: Request):
    # В уведомлениях о записи уже сохранены ссылки с date, training и booking.
    target = SPARTA_WORKSPACE + (f"?{request.url.query}" if request.url.query else "")
    return RedirectResponse(target, status_code=302, headers={"Cache-Control": "no-store"})


@router.get(SPARTA_WORKSPACE, response_class=HTMLResponse, include_in_schema=False)
async def sparta_business_workspace(request: Request, db: AsyncSession = Depends(get_db)):
    from fastapi import HTTPException

    from app.api.v1.endpoints.sport import require_sport_management_access
    from app.services.sport_clock import sport_club_timezone
    from app.web.pages.sport import render_sport_gym_template

    headers = {"Cache-Control": "private, no-store"}
    try:
        organization, _, _, _ = await require_sport_management_access(request, db, "sparta")
    except HTTPException as error:
        if error.status_code == 401:
            target = SPARTA_WORKSPACE + (f"?{request.url.query}" if request.url.query else "")
            return RedirectResponse(
                "/sport/login?redirect=" + quote(target, safe=""), status_code=302, headers=headers,
            )
        return HTMLResponse(
            render_status_page(error.status_code, "Кабинет клуба", error.detail, sport=True),
            status_code=error.status_code, headers=headers,
        )

    return HTMLResponse(render_sport_gym_template(
        slug=organization.slug, name=organization.name, city=organization.city,
        logo_url=organization.logo_url, timezone=sport_club_timezone(organization).key,
        authenticated=True, admin_workspace=True,
    ), headers=headers)


@router.get("/sport/sparta", response_class=HTMLResponse, include_in_schema=False)
@router.get("/sport/sparta/", response_class=HTMLResponse, include_in_schema=False)
async def sparta_sport_page(request: Request, db: AsyncSession = Depends(get_db)):
    from app.models.sport import (
        SportCoach,
        SportDiscipline,
        SportGalleryImage,
        SportMembershipPlan,
        SportOrganization,
        SportVenue,
    )
    from app.web.pages.sport import render_sport_gym_template
    from app.services.sport_clock import sport_club_timezone

    organization = (
        await db.execute(
            select(SportOrganization).where(
                SportOrganization.slug == "sparta",
                SportOrganization.is_published.is_(True), SportOrganization.order_access(),
            )
        )
    ).scalar_one_or_none()
    if organization is None:
        return HTMLResponse(content=render_status_page(
            404, "Страница не найдена", "Организация не опубликована.", sport=True,
        ), status_code=404)

    if request.url.path.rstrip("/") == "/sport/sparta/account":
        return await _render_sport_club_cabinet(request, db, organization, await get_current_user_from_cookie(request, db))

    venues = (
        await db.execute(
            select(SportVenue)
            .where(SportVenue.organization_id == organization.id, SportVenue.is_active.is_(True))
            .order_by(SportVenue.sort_order, SportVenue.id)
        )
    ).scalars().all()
    coaches = (
        await db.execute(
            select(SportCoach)
            .where(SportCoach.organization_id == organization.id, SportCoach.is_active.is_(True))
            .order_by(SportCoach.sort_order, SportCoach.id)
        )
    ).scalars().all()
    disciplines = (
        await db.execute(
            select(SportDiscipline)
            .where(SportDiscipline.organization_id == organization.id, SportDiscipline.is_active.is_(True))
            .order_by(SportDiscipline.sort_order, SportDiscipline.id)
        )
    ).scalars().all()
    plans = (
        await db.execute(
            select(SportMembershipPlan)
            .where(SportMembershipPlan.organization_id == organization.id, SportMembershipPlan.is_active.is_(True))
            .order_by(SportMembershipPlan.sort_order, SportMembershipPlan.id)
        )
    ).scalars().all()
    gallery = (
        await db.execute(
            select(SportGalleryImage)
            .where(SportGalleryImage.organization_id == organization.id, SportGalleryImage.is_active.is_(True))
            .order_by(SportGalleryImage.sort_order, SportGalleryImage.id)
        )
    ).scalars().all()

    return HTMLResponse(content=render_sport_gym_template(
        slug=organization.slug,
        name=organization.name,
        city=organization.city,
        logo_url=organization.logo_url,
        description=organization.description,
        address=organization.address or "",
        venues=venues,
        coaches=coaches,
        disciplines=disciplines,
        plans=plans,
        gallery=gallery,
        timezone=sport_club_timezone(organization).key,
        authenticated=bool(await get_current_user_from_cookie(request, db)),
    ), headers={"Cache-Control": "private, no-store"})


@router.get("/sport/sparta/{path:path}", response_class=HTMLResponse, include_in_schema=False)
async def sparta_sport_subpage(path: str, request: Request, db: AsyncSession = Depends(get_db)):
    return await sparta_sport_page(request, db)


@router.get("/sport/{slug}", response_class=HTMLResponse, include_in_schema=False)
async def sport_organization_page(
    slug: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    from app.models.sport import (
        SportCoach,
        SportDiscipline,
        SportGalleryImage,
        SportGymMember,
        SportMembershipPlan,
        SportOrganization,
        SportVenue,
    )
    from app.web.pages.sport import render_sport_gym_template
    from app.services.sport_clock import sport_club_timezone

    organization = (
        await db.execute(
            select(SportOrganization).where(
                SportOrganization.slug == slug, SportOrganization.order_access(),
            )
        )
    ).scalar_one_or_none()
    if organization is None:
        return HTMLResponse(
            content=render_status_page(
                404, "Страница не найдена", "Спортивная организация не найдена.",
                sport=True,
            ),
            status_code=404,
        )
    if not organization.is_published:
        user = await get_current_user_from_cookie(request, db)
        member_id = None if user is None else await db.scalar(
            select(SportGymMember.id).where(
                SportGymMember.organization_id == organization.id,
                SportGymMember.user_id == user.id,
                SportGymMember.is_active.is_(True),
            )
        )
        coach_id = None if user is None else await db.scalar(
            select(SportCoach.id).where(
                SportCoach.organization_id == organization.id,
                SportCoach.user_id == user.id,
                SportCoach.is_active.is_(True),
            )
        )
        if member_id is None and coach_id is None:
            return HTMLResponse(
                content=render_status_page(
                    404, "Страница не найдена", "Организация не опубликована.",
                    sport=True,
                ),
                status_code=404,
            )

    venues = (
        await db.execute(
            select(SportVenue)
            .where(SportVenue.organization_id == organization.id, SportVenue.is_active.is_(True))
            .order_by(SportVenue.sort_order, SportVenue.id)
        )
    ).scalars().all()
    coaches = (
        await db.execute(
            select(SportCoach)
            .where(SportCoach.organization_id == organization.id, SportCoach.is_active.is_(True))
            .order_by(SportCoach.sort_order, SportCoach.id)
        )
    ).scalars().all()
    disciplines = (
        await db.execute(
            select(SportDiscipline)
            .where(SportDiscipline.organization_id == organization.id, SportDiscipline.is_active.is_(True))
            .order_by(SportDiscipline.sort_order, SportDiscipline.id)
        )
    ).scalars().all()
    plans = (
        await db.execute(
            select(SportMembershipPlan)
            .where(SportMembershipPlan.organization_id == organization.id, SportMembershipPlan.is_active.is_(True))
            .order_by(SportMembershipPlan.sort_order, SportMembershipPlan.id)
        )
    ).scalars().all()
    gallery = (
        await db.execute(
            select(SportGalleryImage)
            .where(SportGalleryImage.organization_id == organization.id, SportGalleryImage.is_active.is_(True))
            .order_by(SportGalleryImage.sort_order, SportGalleryImage.id)
        )
    ).scalars().all()

    return HTMLResponse(content=render_sport_gym_template(
        slug=organization.slug,
        name=organization.name,
        city=organization.city,
        logo_url=organization.logo_url,
        description=organization.description,
        address=organization.address or "",
        venues=venues,
        coaches=coaches,
        disciplines=disciplines,
        plans=plans,
        gallery=gallery,
        timezone=sport_club_timezone(organization).key,
        authenticated=bool(await get_current_user_from_cookie(request, db)),
    ), headers={"Cache-Control": "private, no-store"})


@router.get("/sport/{slug}/{path:path}", response_class=HTMLResponse, include_in_schema=False)
async def sport_organization_subpage(
    slug: str,
    path: str,
    request: Request,
    db: AsyncSession = Depends(get_db),
):
    if path.rstrip("/") == "account":
        return RedirectResponse(_sport_club_cabinet_location(request, slug), status_code=302)
    return await sport_organization_page(slug, request, db)


@router.get("/", response_class=HTMLResponse)
async def home_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Главная страница."""
    user = await get_current_user_from_cookie(request, db)
    html = await render_home_page(db, user)
    return HTMLResponse(content=html)


@router.get("/salons", response_class=HTMLResponse)
async def salons_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Страница со списком салонов (серверные фильтры/поиск/сортировка).
    ?partial=1 → только сетка карточек (для AJAX-подмены на фронт-этапе)."""
    user = await get_current_user_from_cookie(request, db)
    from app.web.pages.salons import render_salons_page, parse_salon_query
    params = parse_salon_query(request, default_city=(getattr(user, "city", "") or ""))
    params.include_external = True
    partial = request.query_params.get("partial") == "1"
    page_html = await render_salons_page(db, user, params, partial)
    return HTMLResponse(content=page_html)


@router.get("/evening-deals", response_class=HTMLResponse)
async def evening_deals_page(request: Request, city: str = None, db: AsyncSession = Depends(get_db)):
    """Публичная подборка «вечерние окна со скидкой» (ссылка из ТГ-рассылки)."""
    user = await get_current_user_from_cookie(request, db)
    from app.web.pages.evening_deals import render_evening_deals_page
    html = await render_evening_deals_page(db, city, user)
    return HTMLResponse(content=html)


@router.get("/salons/{salon_id}", response_class=HTMLResponse)
async def salon_detail_page(salon_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Страница конкретного салона.

    ?master=&service=&slot= — предвыбор из карточки каталога: человек нажал на
    свободное окно в списке, и повторять за него те же три шага незачем.
    Значения проверяет сам виджет записи по своим данным; здесь они только
    приводятся к числу, чтобы в разметку не уехала чужая строка.
    """
    user = await get_current_user_from_cookie(request, db)
    from app.web.pages.salon_detail import render_salon_detail

    def _int(name: str):
        raw = request.query_params.get(name)
        try:
            return int(raw) if raw else None
        except (TypeError, ValueError):
            return None

    slot = (request.query_params.get("slot") or "")[:16]
    preset = {"master": _int("master"), "service": _int("service"), "slot": slot or None}
    html = await render_salon_detail(db, salon_id, user, preset=preset)
    return HTMLResponse(content=html)


@router.get("/masters/{master_id}", response_class=HTMLResponse)
async def master_detail_page(master_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    """Страница конкретного мастера."""
    user = await get_current_user_from_cookie(request, db)
    from app.web.pages.master_detail import NotFoundPage, render_master_detail
    html = await render_master_detail(db, master_id, user)
    return HTMLResponse(content=html, status_code=404 if isinstance(html, NotFoundPage) else 200)


@router.get("/book/{salon_id}", response_class=HTMLResponse)
async def guest_booking_page(salon_id: int, db: AsyncSession = Depends(get_db)):
    """Публичная запись без регистрации (по ссылке/QR салона)."""
    from app.web.pages.guest_booking import render_guest_booking_page
    return HTMLResponse(content=await render_guest_booking_page(db, salon_id))


@router.get("/guest-booking/{token}", response_class=HTMLResponse)
async def guest_manage_page(token: str, notice: str = "", db: AsyncSession = Depends(get_db)):
    """Просмотр, перенос и отмена гостевой брони по токену."""
    from app.web.pages.guest_booking import render_guest_manage_page
    return HTMLResponse(content=await render_guest_manage_page(db, token, notice))


@router.get("/book/{salon_id}/qr")
async def guest_booking_qr(salon_id: int, request: Request):
    """PNG QR-код на публичную страницу записи салона (для печати на ресепшене)."""
    import io
    import qrcode
    from fastapi import Response

    url = f"{request.url.scheme}://{request.url.netloc}/book/{salon_id}"
    img = qrcode.make(url)
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return Response(content=buf.getvalue(), media_type="image/png")


# ── PWA (установка на экран смартфона) ───────────────────────────────────────
_SW_JS = """
const CACHE = 'rumi-offline-v1';
const OFFLINE = '/offline';
self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(CACHE).then((c) => c.add(OFFLINE)).then(() => self.skipWaiting()));
});
self.addEventListener('activate', (e) => {
  e.waitUntil(
    caches.keys()
      .then((ks) => Promise.all(ks.filter((k) => k !== CACHE).map((k) => caches.delete(k))))
      .then(() => self.clients.claim())
  );
});
self.addEventListener('fetch', (e) => {
  const req = e.request;
  // Офлайн-страница нужна только для навигации. Фото и другие ресурсы
  // загружает браузер напрямую: connect-src воркера строже, чем img-src страницы.
  if (req.method !== 'GET' || req.mode !== 'navigate' ||
      new URL(req.url).origin !== self.location.origin) return;
  e.respondWith(fetch(req).catch(() => caches.match(OFFLINE)));
});
"""

_OFFLINE_HTML = """<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Нет сети — Руми</title></head>
<body style="font-family:system-ui,-apple-system,sans-serif;display:flex;min-height:100vh;align-items:center;justify-content:center;margin:0;background:var(--color-surface);color:var(--color-heading)">
<div style="text-align:center;padding:2rem">
<div style="font-size:1.6rem;font-weight:700;color:var(--color-accent-text)">руми.</div>
<p style="color:var(--color-muted)">Нет подключения к интернету.<br>Проверьте связь и попробуйте снова.</p>
<button onclick="location.reload()" style="background:var(--color-accent);color:var(--color-on-dark);border:none;border-radius:var(--radius-16);padding:.7rem 1.3rem;min-height:44px;font-size:1rem;cursor:pointer">Обновить</button>
</div></body></html>"""


@router.get("/manifest.webmanifest", include_in_schema=False)
async def pwa_manifest():
    import json
    from fastapi import Response
    manifest = {
        "name": "Руми — запись в салоны красоты",
        "short_name": "Руми",
        "description": "Онлайн-запись в салоны красоты и к мастерам",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "lang": "ru",
        # Те же значения, что у --color-background и --color-accent: с этими
        # цветами система рисует заставку и полосу состояния установленного
        # приложения, и расхождение видно в первую секунду запуска.
        "background_color": "var(--color-background)",
        "theme_color": "var(--color-accent)",
        "icons": [
            {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png"},
            {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png"},
            {"src": "/static/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    return Response(content=json.dumps(manifest, ensure_ascii=False),
                    media_type="application/manifest+json")


@router.get("/sw.js", include_in_schema=False)
async def pwa_service_worker():
    from fastapi import Response
    return Response(content=_SW_JS, media_type="application/javascript",
                    headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})


@router.get("/offline", response_class=HTMLResponse, include_in_schema=False)
async def pwa_offline():
    return HTMLResponse(content=_OFFLINE_HTML)


@router.get("/profile", response_class=HTMLResponse)
async def profile_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Страница профиля.

    ``success`` и ``error`` из адреса ОБЯЗАТЕЛЬНО доходят до страницы: все
    формы профиля отвечают редиректом на /profile?success=… либо ?error=…
    (см. api/v1/endpoints/users.py — там два десятка таких ответов), а эта
    ручка их не читала вовсе. Человек менял пароль и не видел ни «готово», ни
    «неверный текущий пароль»: страница просто перезагружалась.
    """
    from app.web.pages.profile import render_profile_page

    from app.services.cabinet_badge import load_badges

    user = await get_current_user_from_cookie(request, db)
    departure = None
    if user:
        # Что уйдёт вместе с аккаунтом — до кнопки, а не после (решение 0016).
        from app.services.departure import plan_account_departure
        departure = await plan_account_departure(db, user)
    sport_route = request.url.path.rstrip("/") == "/sport/profile"
    direction = "sport" if sport_route else request.query_params.get("direction")
    if not direction and request.cookies.get("sport_profile_return") and ("success" in request.query_params or "error" in request.query_params):
        direction = "sport"
    sparta_entry = direction == "sport" and request.query_params.get("club") == "sparta"
    sparta_return = sparta_entry or (
        not direction and request.cookies.get("rumi_profile_club") == "sparta"
        and ("success" in request.query_params or "error" in request.query_params)
    )
    if not direction and request.cookies.get("rumi_direction") == "sport":
        direction = "sport"
    response = HTMLResponse(content=render_profile_page(
        user,
        success=request.query_params.get("success"),
        error=request.query_params.get("error"),
        badges=await load_badges(db, user),
        departure=departure,
        sport=direction == "sport" or sparta_return,
        sparta_return=sparta_return,
        sport_clubs=await _sport_profile_clubs(db, user) if user and (direction == "sport" or sparta_return) else None,
    ))
    if sport_route and user:
        response.set_cookie("sport_profile_return", "1", path="/profile", max_age=3600,
                            httponly=True, secure=settings.COOKIE_SECURE, samesite="lax")
    elif direction != "sport" and request.cookies.get("sport_profile_return"):
        response.delete_cookie("sport_profile_return", path="/profile")
    if sparta_entry and user:
        response.set_cookie("rumi_profile_club", "sparta", path="/profile", max_age=3600,
                            httponly=True, secure=settings.COOKIE_SECURE, samesite="lax")
    elif not sparta_return and request.cookies.get("rumi_profile_club"):
        response.delete_cookie("rumi_profile_club", path="/profile")
    return response


@router.get("/bookings", response_class=HTMLResponse)
async def bookings_page(
    request: Request,
    db: AsyncSession = Depends(get_db)
):
    """Страница 'Мои записи'."""
    from app.web.pages.bookings import render_bookings_page

    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/login?redirect=/bookings", status_code=302)

    # reviewed=1 ставит форма отзыва (endpoints/reviews.py) при отправке без
    # JS — признак жил в адресе, но страница о нём не знала.
    notice = request.query_params.get("notice") or ""
    if not notice and request.query_params.get("reviewed") == "1":
        notice = "reviewed"
    direction = request.query_params.get("direction")
    if not direction and request.cookies.get("rumi_direction") == "sport":
        direction = "sport"
    return HTMLResponse(content=await render_bookings_page(db, user, notice=notice, sport=(direction == "sport")))


@router.get("/favorites", response_class=HTMLResponse)
async def favorites_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Страница 'Избранное'."""
    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/login?redirect=/favorites", status_code=302)
    from app.web.pages.favorites import render_favorites_page

    # added=1 / removed=1 ставит toggle-эндпоинт при переходе без JS.
    notice = request.query_params.get("notice") or ""
    if not notice:
        for flag in ("added", "removed"):
            if request.query_params.get(flag) == "1":
                notice = flag
                break
    direction = request.query_params.get("direction")
    if not direction and request.cookies.get("rumi_direction") == "sport":
        direction = "sport"
    return HTMLResponse(content=await render_favorites_page(db, user, notice=notice, sport=(direction == "sport")))


@router.get("/business", response_class=HTMLResponse)
async def business_landing_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Страница «Для бизнеса» (лендинг)."""
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_business_landing_page(user))


@router.get("/business/tbank/rko", response_class=HTMLResponse)
async def business_tbank_rko_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Партнёрская страница Т-Банка — расчётный счёт (РКО)."""
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_tbank_rko_page(user))


@router.get("/business/tbank/registration", response_class=HTMLResponse)
async def business_tbank_registration_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Партнёрская страница Т-Банка — регистрация ИП/ООО."""
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_tbank_registration_page(user))


@router.get("/business/tbank/credit", response_class=HTMLResponse)
async def business_tbank_credit_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Партнёрская страница Т-Банка — кредиты для бизнеса."""
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_tbank_credit_page(user))


@router.get("/business/dashboard", response_class=HTMLResponse)
async def business_dashboard_page(
    request: Request,
    salon_id: int = None,
    db: AsyncSession = Depends(get_db)
):
    """Бизнес-панель с аналитикой."""
    from app.web.pages.business import render_business_dashboard
    from app.api.deps import get_user_primary_salon_id, get_salon_membership

    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/login?redirect=/business/dashboard", status_code=302)

    # Мастер чужого салона, открывший свой, иначе до мастерской панели не
    # доходит: ниже свой салон всегда побеждает. ?as=master — явный вход туда.
    # Салон берётся ТОЛЬКО из карточки: параметр выбирает вид, а не салон, и
    # подставленный salon_id чужую панель не откроет (решение 0015, п. 5).
    if request.query_params.get("as") == "master":
        response = await _master_panel_by_card(db, user, request.query_params)
        if response is not None:
            return response

    # salon_id из URL (явное переключение через свитчер) в приоритете; если его
    # нет — пробуем салон, запомненный в cookie с прошлого визита, и только
    # если он тоже недоступен — стандартную эвристику get_user_primary_salon_id.
    resolved_id = None
    if salon_id is not None:
        resolved_id = await get_user_primary_salon_id(db, user.id, salon_id)
    if resolved_id is None:
        last_salon_cookie = request.cookies.get("last_salon_id")
        if last_salon_cookie and last_salon_cookie.isdigit():
            resolved_id = await get_user_primary_salon_id(db, user.id, int(last_salon_cookie))
    if resolved_id is None:
        resolved_id = await get_user_primary_salon_id(db, user.id, None)

    if resolved_id is not None:
        salon = (await db.execute(select(Salon).where(Salon.id == resolved_id))).scalar_one_or_none()
        membership = await get_salon_membership(db, user.id, resolved_id)
        if salon and membership:
            response = HTMLResponse(content=await render_business_dashboard(db, user, salon, membership, request.query_params))
            response.set_cookie(
                key="last_salon_id",
                value=str(resolved_id),
                httponly=True,
                secure=settings.COOKIE_SECURE,
                max_age=365 * 24 * 60 * 60,
                samesite="lax",
                path="/",
            )
            return response

    response = await _master_panel_by_card(db, user, request.query_params)
    if response is not None:
        return response

    return RedirectResponse(url="/business/register-salon", status_code=302)


async def _master_panel_by_card(db: AsyncSession, user, query_params):
    """Мастерская панель по активной карточке мастера, либо None, если карточки нет."""
    master = (await db.execute(select(Master).where(Master.user_id == user.id, Master.is_active == True))).scalar_one_or_none()
    if master is None:
        return None
    from app.web.pages.business.master_dashboard import render_master_business_dashboard
    salon = (await db.execute(select(Salon).where(Salon.id == master.salon_id))).scalar_one_or_none()
    if salon is None:
        return None
    return HTMLResponse(content=await render_master_business_dashboard(db, user, salon, master, query_params))


@router.get("/business/register-salon", response_class=HTMLResponse)
async def register_salon_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Анкета регистрации салона."""
    from app.web.pages.register_salon import render_register_salon_page

    user = await get_current_user_from_cookie(request, db)
    if not user or (not user.has_role("business") and not user.has_role("admin")):
        return RedirectResponse(url="/login?redirect=/business/register-salon", status_code=302)
    return HTMLResponse(content=render_register_salon_page(user))


@router.get("/business/my-salon", response_class=HTMLResponse)
async def my_salon_page_redirect():
    """Редирект на панель с вкладкой редактирования."""
    return RedirectResponse(url="/business/dashboard?tab=edit", status_code=302)


@router.get("/business/clients/{client_id}", response_class=HTMLResponse)
async def client_card_page(
    client_id: int,
    request: Request,
    salon_id: int = None,
    db: AsyncSession = Depends(get_db)
):
    """Детальная карточка клиента."""
    from app.crm.tabs.client_card import render_client_card
    from app.api.deps import get_user_primary_salon_id, get_salon_membership

    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url=f"/login?redirect=/business/clients/{client_id}", status_code=302)

    resolved_id = await get_user_primary_salon_id(db, user.id, salon_id)
    if resolved_id is None:
        return RedirectResponse(url="/business/register-salon", status_code=302)

    salon = (await db.execute(select(Salon).where(Salon.id == resolved_id))).scalar_one_or_none()
    membership = await get_salon_membership(db, user.id, resolved_id)
    if not salon or not membership:
        return RedirectResponse(url="/business/register-salon", status_code=302)

    # Чужой человек и несуществующий id неразличимы: обоим одна и та же 404.
    from app.services.salon_clients import is_salon_client
    known = await is_salon_client(db, salon.id, client_id)
    return HTMLResponse(content=await render_client_card(db, salon, user, client_id),
                        status_code=200 if known else 404)


@router.get("/master/dashboard", response_class=HTMLResponse)
async def master_dashboard_page_route():
    return RedirectResponse(url="/business/dashboard", status_code=302)


@router.get("/master/inventory", response_class=HTMLResponse)
async def master_inventory_page_route(request: Request, db: AsyncSession = Depends(get_db)):
    from app.web.pages.master.inventory import render_master_inventory

    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/login?redirect=/master/inventory", status_code=302)
    # По карточке, а не по role: владелец своего салона остаётся мастером, хотя
    # заявка переписала ему роль в BUSINESS (см. require_is_master).
    if not getattr(user, "has_master_profile", False):
        return RedirectResponse(url="/", status_code=302)

    return HTMLResponse(content=await render_master_inventory(
        db, user, audit_id=request.query_params.get("audit_id")
    ))


@router.get("/admin", response_class=HTMLResponse)
async def admin_page(request: Request, db: AsyncSession = Depends(get_db)):
    from app.web.pages.admin_panel import render_admin_panel

    user = await get_current_user_from_cookie(request, db)
    if not user or not user.has_role("admin") or not user.is_active:
        return RedirectResponse(url="/login?redirect=/admin", status_code=302)

    return HTMLResponse(content=await render_admin_panel(db, user, request.query_params))


@router.get("/business/checkout", response_class=HTMLResponse)
async def business_checkout_page(request: Request, db: AsyncSession = Depends(get_db)):
    plan = request.query_params.get("plan", "business")
    user = await get_current_user_from_cookie(request, db)
    from app.web.pages.business_checkout import render_business_checkout_page
    current = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return HTMLResponse(content=render_business_checkout_page(
        plan, user, for_master=request.query_params.get("for") == "master", current_url=current))


@router.get("/salons/{salon_id}/book", response_class=HTMLResponse)
async def book_service_page(salon_id: int, request: Request, db: AsyncSession = Depends(get_db)):
    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url=f"/login?redirect=/salons/{salon_id}/book", status_code=302)
    
    result = await db.execute(select(Salon).where(Salon.id == salon_id))
    salon = result.scalar_one_or_none()
    if not salon or salon.archived_at is not None:
        return HTMLResponse(content="<h1>Салон недоступен для записи</h1>", status_code=404)
    
    masters_result = await db.execute(select(Master).where(Master.salon_id == salon_id, live_master()))
    masters = masters_result.scalars().all()
    
    masters_options = ""
    for m in masters:
        user_res = await db.execute(select(User).where(User.id == m.user_id))
        master_user = user_res.scalar_one_or_none()
        name = master_user.full_name if master_user else "Мастер"
        masters_options += f'<option value="{m.id}">{name} — {e(m.specialization)}</option>'
    
    html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Запись — {e(salon.name)} — руми</title>
    {get_base_styles()}
</head>
<body>
    {render_header("salons", user)}
    <div class="section-container" style="padding-top:2rem;max-width:500px;margin:0 auto">
        <h1 class="text-display" style="font-size:1.75rem;margin-bottom:0.5rem">Запись в {e(salon.name)}</h1>
        <p class="text-muted" style="margin-bottom:2rem">Выберите мастера и услугу</p>
        <form action="/api/v1/bookings" method="post">
            <input type="hidden" name="salon_id" value="{salon_id}">
            <div style="margin-bottom:1rem">
                <label style="display:block;font-weight:500;margin-bottom:0.5rem">Мастер</label>
                <select name="master_id" class="custom-select" required>
                    <option value="">Выберите мастера</option>
                    {masters_options}
                </select>
            </div>
            <div style="margin-bottom:1rem">
                <label style="display:block;font-weight:500;margin-bottom:0.5rem">Услуга</label>
                <select name="service_id" class="custom-select" required onchange="updatePriceAndTime(this)">
                    <option value="">Сначала выберите мастера</option>
                </select>
            </div>
            <div style="margin-bottom:1rem">
                <label style="display:block;font-weight:500;margin-bottom:0.5rem">Дата и время</label>
                <input type="datetime-local" name="start_time" style="width:100%;padding:0.75rem;border:1px solid var(--color-border);border-radius:var(--radius-8)" required>
            </div>
            <button type="submit" class="btn-primary" style="width:100%">Записаться</button>
        </form>
    </div>
    
    <script>
        document.querySelector('select[name="master_id"]').addEventListener('change', async function() {{
            const masterId = this.value;
            const serviceSelect = document.querySelector('select[name="service_id"]');
            
            if (!masterId) {{
                serviceSelect.innerHTML = '<option value="">Сначала выберите мастера</option>';
                return;
            }}
            
            try {{
                const response = await fetch(`/api/v1/masters/${{masterId}}/services`);
                const services = await response.json();
                
                serviceSelect.innerHTML = '<option value="">Выберите услугу</option>';
                services.forEach(service => {{
                    const price = service.price_max == null
                        ? `${{service.price.toLocaleString('ru-RU')}} ₽`
                        : `от ${{service.price.toLocaleString('ru-RU')}} до ${{service.price_max.toLocaleString('ru-RU')}} ₽`;
                    serviceSelect.innerHTML += `<option value="${{service.id}}" data-price="${{service.price}}" data-duration="${{service.duration_minutes}}">${{e(service.name)}} — ${{price}} (${{service.duration_minutes}} мин)</option>`;
                }});
            }} catch (error) {{
                console.error('Ошибка загрузки услуг:', error);
            }}
        }});
        
        function updatePriceAndTime(select) {{
            const selectedOption = select.options[select.selectedIndex];
            if (selectedOption && selectedOption.dataset.price) {{
                console.log('Цена:', selectedOption.dataset.price);
            }}
        }}
    </script>
</body>
</html>"""
    return HTMLResponse(content=html)


def _alert(msg: str) -> str:
    if not msg:
        return ""
    return (
        '<div style="background:var(--color-danger-light);color:var(--color-danger);border:1px solid var(--color-danger-border);'
        'border-radius:var(--radius-8);padding:0.75rem 1rem;margin-bottom:1rem;font-size:0.875rem">'
        f'{msg}</div>'
    )


@router.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    return HTMLResponse(content=render_login_page(request))


@router.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    return register_page_response(request)


@router.get("/logout", response_class=HTMLResponse)
async def logout_page(request: Request):
    return await logout(request, "/")


@router.get("/about", response_class=HTMLResponse)
async def about_page(request: Request, db: AsyncSession = Depends(get_db)):
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_about_page(user))


# ── Нормативные документы ────────────────────────────────────────────────────
# Отдельные страницы, а не файлы: ч.2 ст.18.1 152-ФЗ требует свободного доступа
# к Политике, а на практике — текстом, доступным для копирования и поиска.
# Адреса /terms и /privacy выбраны не случайно: на них уже ссылалась страница
# подключения салона, и обе ссылки вели на 404.
@router.get("/terms", response_class=HTMLResponse)
async def terms_page(request: Request, db: AsyncSession = Depends(get_db)):
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_legal_page("terms", user))


@router.get("/privacy", response_class=HTMLResponse)
async def privacy_page(request: Request, db: AsyncSession = Depends(get_db)):
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_legal_page("privacy", user))


@router.get("/consent", response_class=HTMLResponse)
async def consent_page(request: Request, db: AsyncSession = Depends(get_db)):
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_legal_page("consent", user))


@router.get("/legal", response_class=HTMLResponse)
async def legal_index_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Список всех документов. Адрес назван в пп. 1.4 и 10.2 Политики ПДн."""
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_legal_index(user))


@router.get("/offer", response_class=HTMLResponse)
async def offer_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Оферта для клиентов — на неё ссылаются условия оплаты подписки."""
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_legal_page("offer", user))


@router.get("/processing", response_class=HTMLResponse)
async def processing_page(request: Request, db: AsyncSession = Depends(get_db)):
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_legal_page("processing", user))


@router.get("/license", response_class=HTMLResponse)
async def license_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Лицензионная оферта для салонов и мастеров."""
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_legal_page("license", user))


@router.get("/contest", response_class=HTMLResponse)
async def contest_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Правила конкурса. Обязательная страница: ст. 9 закона «О рекламе»
    требует объявить организатора, сроки, условия и порядок выдачи призов."""
    from app.web.pages.contest import render_contest_page

    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_contest_page(user))


@router.get("/connect/vk", response_class=HTMLResponse)
async def connect_vk_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Привязка ВКонтакте одним экраном — сюда ведёт кнопка из бота."""
    from app.services.vk_link import create_code
    from app.web.pages.connect_vk import render_already_linked, render_connect_vk

    user = await get_current_user_from_cookie(request, db)
    if not user:
        # Возврат ровно сюда: человек пришёл из бота, и терять его нельзя.
        return RedirectResponse(url="/login?redirect=%2Fconnect%2Fvk", status_code=302)
    # ?to= — из какого сообщества человек пришёл: туда его и вернём, иначе
    # кнопка из клиентского бота уводила бы в бизнесовый диалог.
    from app.services import vk_community

    community = next((c for c in vk_community.ALL
                      if c.audience.value == request.query_params.get("to") and c.address), None)
    if community is None:
        community = next((c for c in vk_community.ALL if c.address == settings.vk_link_address
                          and c.address), None)
    if community is None:
        return RedirectResponse(url="/profile", status_code=302)
    if getattr(user, community.peer_field, None):
        return HTMLResponse(content=render_already_linked(user))
    return HTMLResponse(content=render_connect_vk(user, await create_code(user.id),
                                                  community.address))


@router.get("/dlya-masterov", response_class=HTMLResponse)
async def master_landing_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Лендинг для частных мастеров под рекламу в Яндекс Директе."""
    from app.web.pages.master_landing import render_master_landing_page

    user = await get_current_user_from_cookie(request, db)
    response = HTMLResponse(content=render_master_landing_page(request.query_params, user))
    # Страница для рекламы, не для поиска: noindex и в заголовке ответа.
    response.headers["X-Robots-Tag"] = "noindex, nofollow"
    return response


@router.get("/cookies", response_class=HTMLResponse)
async def cookies_page(request: Request, db: AsyncSession = Depends(get_db)):
    """Политика cookie. Адрес /cookies зашит в саму Политику (п. 6.1)."""
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_legal_page("cookies", user))


@router.get("/tariffs", response_class=HTMLResponse)
async def tariffs_page(request: Request, tab: str = "plans", db: AsyncSession = Depends(get_db)):
    """«Тарифы и информация» — тарифы платформы, документы, инструкции по сайту."""
    user = await get_current_user_from_cookie(request, db)
    from app.web.pages.tariffs import render_tariffs_page
    return HTMLResponse(content=render_tariffs_page(user, tab))


@router.get("/model", response_class=HTMLResponse)
async def model_landing_page(request: Request, db: AsyncSession = Depends(get_db)):
    user = await get_current_user_from_cookie(request, db)
    return HTMLResponse(content=render_model_landing_page(user))


@router.get("/model/join", response_class=HTMLResponse)
async def model_join_page(request: Request, db: AsyncSession = Depends(get_db)):
    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/login?redirect=/model/join", status_code=302)
    from app.models.models import ModelPhoto
    photos = (await db.execute(
        select(ModelPhoto).where(ModelPhoto.model_user_id == user.id).order_by(ModelPhoto.id)
    )).scalars().all()
    return HTMLResponse(content=render_model_join_page(user, photos=[{"id": p.id, "url": p.url} for p in photos]))


@router.get("/model/dashboard", response_class=HTMLResponse)
async def model_dashboard_page(request: Request, db: AsyncSession = Depends(get_db)):
    user = await get_current_user_from_cookie(request, db)
    if not user:
        return RedirectResponse(url="/login?redirect=/model/dashboard", status_code=302)
    from app.web.pages.model_dashboard import render_model_dashboard
    return HTMLResponse(content=await render_model_dashboard(db, user))


@router.get("/book", response_class=HTMLResponse)
async def book_page(request: Request, db: AsyncSession = Depends(get_db)):
    params = dict(request.query_params)
    master_id = int(params.get("master_id", 0))
    service_id = int(params.get("service_id", 0))
    time_str = params.get("time", "")
    
    user = await get_current_user_from_cookie(request, db)
    
    master = (await db.execute(select(Master).where(Master.id == master_id))).scalar_one_or_none()
    service = (await db.execute(select(ServiceModel).where(ServiceModel.id == service_id))).scalar_one_or_none()
    
    if not master or not service:
        return HTMLResponse(content="<h1>Ошибка: мастер или услуга не найдены</h1>", status_code=404)
    
    master_user = (await db.execute(select(User).where(User.id == master.user_id))).scalar_one_or_none()
    master_name = master_user.full_name if master_user else "Мастер"
    salon = (await db.execute(select(Salon).where(Salon.id == master.salon_id))).scalar_one_or_none()
    if salon and salon.archived_at is not None:
        return HTMLResponse(content="<h1>Салон недоступен для записи</h1>", status_code=404)
    salon_name = salon.name if salon else "Салон"
    
    html = f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>Подтверждение записи — руми</title>
    {get_base_styles()}
</head>
<body style="background:var(--color-surface-alt);min-height:100vh;display:flex;align-items:center;justify-content:center">
<div class="card" style="max-width:500px;width:100%;padding:2rem">
    <h2 style="margin-bottom:1.5rem">Подтверждение записи</h2>
    
    <div style="margin-bottom:1rem;padding:1rem;background:var(--color-surface-alt);border-radius:var(--radius-16)">
        <p><strong>{ICON_BUILDING2} Салон:</strong> {e(salon_name)}</p>
        <p><strong>{ICON_SCISSORS} Мастер:</strong> {e(master_name)}</p>
        <p><strong>{ICON_SCISSORS} Услуга:</strong> {e(service.name)}</p>
        <p><strong>{ICON_CLOCK} Длительность:</strong> {service.duration_minutes} мин</p>
        <p><strong>{ICON_CALENDAR_DAYS} Время:</strong> {time_str.replace('T', ' ')}</p>
        <p><strong>{ICON_MONEY} Цена:</strong> <span style="font-size:1.25rem;font-weight:700;color:var(--color-accent-text)">{e(format_service_price(service.price, service.price_max))}</span></p>
    </div>
    
    <form action="/api/v1/bookings/confirm" method="post">
        <input type="hidden" name="master_id" value="{master_id}">
        <input type="hidden" name="service_id" value="{service_id}">
        <input type="hidden" name="start_time" value="{time_str}">
        <button type="submit" class="btn-primary" style="width:100%;padding:1rem;font-size:1rem">Подтвердить запись</button>
    </form>
    
    <a href="/salons/{master.salon_id}" style="display:block;text-align:center;margin-top:1rem;color:var(--color-muted);font-size:0.9rem">← Назад к салону</a>
</div>
</body>
</html>"""
    
    return HTMLResponse(content=html)


@router.get("/robots.txt", include_in_schema=False)
async def robots_txt():
    from fastapi.responses import PlainTextResponse
    return PlainTextResponse(
        "User-agent: *\n"
        "Disallow: /admin\n"
        "Disallow: /business/\n"
        "Disallow: /profile\n"
        "Disallow: /bookings\n"
        "Disallow: /favorites\n"
        "Disallow: /api/\n"
        "Allow: /\n"
        f"Sitemap: https://rrumi.ru/sitemap.xml\n"
    )


# Файлы подтверждения прав на сайт для панелей вебмастеров. Токен публичный
# по назначению: панель проверяет, что мы можем положить файл в корень домена.
# Держим в коде, а не в окружении, намеренно — файл должен пережить любой
# пересброс .env: пропадёт он, и Яндекс снимет подтверждение прав.
_SITE_VERIFICATION = {
    # Google Search Console, аккаунт Руми. Тело — ровно одна строка, как в
    # файле из панели: Google сверяет её посимвольно.
    "googledd17747d1df164d9.html":
        "google-site-verification: googledd17747d1df164d9.html\n",
    # Яндекс.Вебмастер, аккаунт Руми
    "yandex_dc164c9587b875b2.html": (
        "<html>\n"
        "    <head>\n"
        '        <meta http-equiv="Content-Type" content="text/html; charset=UTF-8">\n'
        "    </head>\n"
        "    <body>Verification: dc164c9587b875b2</body>\n"
        "</html>\n"
    ),
}


@router.get("/{filename}.html", include_in_schema=False)
async def site_verification(filename: str):
    """Отдаёт файл подтверждения прав. Всё остальное — обычная 404-страница.

    Маршрут объявлен ДО catch-all `/{path:path}`, иначе файл забрала бы
    страница «не найдено» и панель вебмастера не увидела бы подтверждения.
    """
    from fastapi.responses import HTMLResponse as _HTML, PlainTextResponse

    body = _SITE_VERIFICATION.get(f"{filename}.html")
    if body is None:
        return _HTML(
            content=render_status_page(
                404, "Страница не найдена",
                "Такой страницы не существует. Возможно, она была удалена или вы набрали неправильный адрес.",
                extra=f'<div class="path">/{e(filename)}.html</div>',
            ),
            status_code=404,
        )
    return PlainTextResponse(content=body, media_type="text/html; charset=utf-8")


@router.get("/sitemap.xml", include_in_schema=False)
async def sitemap_xml(db: AsyncSession = Depends(get_db)):
    from fastapi.responses import Response

    # Приоритет — подсказка роботу, что здесь главное. Формы входа и
    # регистрации из карты убраны: индексировать в них нечего, а «пустые»
    # страницы в карте разбавляют её и тратят краулинговый бюджет.
    static_pages = [
        ("", "1.0"),
        ("salons", "0.9"),
        ("evening-deals", "0.8"),
        ("business", "0.8"),
        ("model", "0.7"),
        ("tariffs", "0.6"),
        ("sport/", "0.8"),
        ("sport/clubs", "0.9"),
        ("sport/business", "0.5"),
        ("sport/tariffs", "0.7"),
        ("about", "0.5"),
        ("legal", "0.3"),
    ]
    # Нормативные документы: их ищут по названию, и они должны находиться.
    from app.web.pages.legal import DOCUMENTS
    static_pages += [(slug, "0.2") for slug in sorted(DOCUMENTS)]

    urls = [(f"{settings.PUBLIC_BASE_URL}/{path}", prio, None)
            for path, prio in static_pages]

    # В карту сайта — только реально публичные салоны: одобрены, опубликованы
    # владельцем и не скрыты (иначе ссылки вели бы на 404 карточки).
    from app.models.models import SalonModerationStatus
    public_salon = (
        Salon.is_active == True,  # noqa: E712
        Salon.is_deleted == False,  # noqa: E712
        Salon.archived_at.is_(None),
        Salon.moderation_status == SalonModerationStatus.APPROVED,
        Salon.published_at.isnot(None),
        booking_access_clause(Salon),
        Salon.is_hidden == False,  # noqa: E712
        salon_has_live_owner(),  # аккаунт владельца не отключён (решение 0016)
    )
    # lastmod берём от published_at: у салона нет updated_at, а дата выхода
    # в публикацию — ближайшее по смыслу «когда страница стала такой».
    salons = (await db.execute(
        select(Salon.id, Salon.published_at).where(*public_salon)
    )).all()
    urls += [(f"{settings.PUBLIC_BASE_URL}/salons/{sid}", "0.8", updated)
             for sid, updated in salons]

    # Страницы мастеров — самостоятельные точки входа («мастер маникюра
    # Томск»), но только из публичных салонов: иначе карта повела бы робота
    # на карточки, которых для гостя не существует.
    masters = (await db.execute(
        select(Master.id)
        .join(Salon, Master.salon_id == Salon.id)
        .where(live_master(), *public_salon)  # noqa: E712
    )).scalars().all()
    urls += [(f"{settings.PUBLIC_BASE_URL}/masters/{mid}", "0.6", None)
             for mid in masters]

    from app.models.sport import SportOrganization

    sport_slugs = (await db.execute(
        select(SportOrganization.slug)
        .where(SportOrganization.is_published.is_(True), SportOrganization.order_access())
        .order_by(SportOrganization.sort_order, SportOrganization.name)
    )).scalars().all()
    urls += [
        (f"{settings.PUBLIC_BASE_URL}/sport/{quote(slug, safe='')}", "0.7", None)
        for slug in sport_slugs
    ]

    def entry(loc: str, priority: str, updated) -> str:
        lastmod = ""
        if updated is not None:
            lastmod = f"<lastmod>{updated.date().isoformat()}</lastmod>"
        return f"<url><loc>{html.escape(loc)}</loc>{lastmod}<priority>{priority}</priority></url>"

    body = "".join(entry(*u) for u in urls)
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">'
        f"{body}</urlset>"
    )
    return Response(content=xml, media_type="application/xml")


@router.get("/consent/promo", response_class=HTMLResponse, include_in_schema=False)
async def evening_deals_consent_page(t: str = ""):
    """Открыта ссылкой из письма. Только показывает вопрос — не записывает."""
    from app.services import ad_consent
    from app.web.pages import ad_consent as page

    if ad_consent.read_token(t) is None:
        return HTMLResponse(content=page.render_bad_link(), status_code=400)
    return HTMLResponse(content=page.render_question(t))


@router.post("/consent/promo", response_class=HTMLResponse, include_in_schema=False)
async def evening_deals_consent_submit(request: Request, db: AsyncSession = Depends(get_db)):
    """Нажатие кнопки — единственное, что записывает согласие."""
    from app.services import ad_consent
    from app.web.pages import ad_consent as page

    form = await request.form()
    user_id = ad_consent.read_token(str(form.get("t") or ""))
    if user_id is None:
        return HTMLResponse(content=page.render_bad_link(), status_code=400)
    try:
        await ad_consent.grant(db, user_id=user_id, source="email_question", request=request)
    except ValueError:
        return HTMLResponse(content=page.render_bad_link(), status_code=400)
    return HTMLResponse(content=page.render_done())


@router.get("/forgot-password", response_class=HTMLResponse)
async def forgot_password_page(request: Request):
    from app.web.pages.password_reset import render_forgot_password_page
    return HTMLResponse(content=render_forgot_password_page(request))


@router.get("/reset-password", response_class=HTMLResponse)
async def reset_password_page(request: Request):
    from app.web.pages.password_reset import render_reset_password_page
    return HTMLResponse(content=render_reset_password_page(request))


def render_status_page(
    code: int,
    title: str,
    message: str,
    extra: str = "",
    *,
    sport: bool = False,
) -> str:
    """Общий каркас для полностраничных ошибок (404, 500 — см. также
    exception_handler(Exception) в app/main.py). Код/заголовок/текст/доп.
    блок (кнопка, путь и т.п.) параметризованы, стиль и низ (быстрые
    ссылки) — общие."""
    body_class = "sport-directory" if sport else ""
    if sport and code == 503:
        links = '<a href="/directions/beauty" class="btn-primary">Перейти в Руми Бьюти</a>'
    elif sport:
        links = (
            '<a href="/sport" class="btn-primary">Руми Спорт</a>'
            '<a href="/sport/clubs" class="btn-outline">Найти клуб</a>'
            '<a href="/sport/business" class="btn-outline">Для клуба</a>'
        )
    else:
        links = (
            f'<a href="/" class="btn-primary">{ICON_HOUSE} На главную</a>'
            f'<a href="/salons" class="btn-outline">{ICON_SCISSORS} Найти салон</a>'
            f'<a href="/model" class="btn-outline">{ICON_CAMERA} Стать моделью</a>'
        )
    return f"""<!DOCTYPE html>
<html lang="ru">
<head>
    <meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
    <title>{title} — {'Руми Спорт' if sport else 'руми'}</title>
    {get_base_styles()}
    <style>
        .notfound {{
            text-align: center;
            padding: 6rem 2rem;
            min-height: 80vh;
            display: flex;
            flex-direction: column;
            align-items: center;
            justify-content: center;
            background: linear-gradient(135deg, var(--page-gradient-1), var(--page-gradient-2));
        }}
        .notfound-code {{
            font-size: 8rem;
            font-weight: 900;
            background: linear-gradient(135deg, var(--color-primary), var(--color-accent));
            -webkit-background-clip: text;
            -webkit-text-fill-color: transparent;
            background-clip: text;
            line-height: 1;
            margin-bottom: 1rem;
        }}
        .notfound h1 {{
            font-size: 2rem;
            color: var(--color-heading);
            margin-bottom: 0.75rem;
        }}
        .notfound p {{
            color: var(--color-muted);
            max-width: 28rem;
            margin: 0 auto 2rem;
            font-size: 1rem;
            line-height: 1.6;
        }}
        .notfound .path {{
            background: var(--color-surface);
            padding: 0.5rem 1rem;
            border-radius: var(--radius-8);
            font-family: monospace;
            font-size: 0.9rem;
            color: var(--color-accent-text);
            border: 1px solid var(--color-border);
            margin-bottom: 1.5rem;
        }}
        .quick-links {{
            display: flex;
            gap: 1rem;
            flex-wrap: wrap;
            justify-content: center;
        }}
    </style>
</head>
<body class="{body_class}">
    <div class="notfound">
        <div class="notfound-code">{code}</div>
        <h1>{title}</h1>
        <p>{message}</p>
        {extra}
        <div class="quick-links">
            {links}
        </div>
    </div>
</body>
</html>"""


@router.get("/{path:path}", response_class=HTMLResponse)
async def not_found_page(request: Request, path: str):
    sport = path == "sport" or path.startswith("sport/")
    html_content = render_status_page(
        404, "Страница не найдена",
        "Такой страницы не существует. Возможно, она была удалена или вы набрали неправильный адрес.",
        extra=f'<div class="path">/{e(path)}</div>',
        sport=sport,
    )
    return HTMLResponse(content=html_content, status_code=404)
