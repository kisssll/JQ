"""Пачки и переходы дневного обзора; уведомления отправляет человек."""

from fastapi import HTTPException
from sqlalchemy import case, exists, func, select
from sqlalchemy.dialects.postgresql import insert

from app.core.config import settings
from app.models.external_catalog import ExternalBotDesk, ExternalCard, ExternalOperatorReview
from app.services import external_catalog as catalog

ACTIVE = ("review", "notify")
BATCH_SIZE = 50
REVIEW_LOCK_NAMESPACE = 791435613


def require_operator(user):
    catalog.gate()
    if not catalog.is_review_operator(user):
        raise HTTPException(403, "Требуется роль оператора дневного обзора")


def open_cards():
    stmt = select(ExternalCard).where(
        ExternalCard.lead_finder_review.is_(True),
        ExternalCard.status == "draft",
        ~exists().where(ExternalOperatorReview.card_id == ExternalCard.id),
    )
    if not settings.EXTERNAL_CATALOG_ALLOW_REAL:
        stmt = stmt.where(ExternalCard.synthetic.is_(True))
    return stmt


def live_reviews(user):
    return select(ExternalOperatorReview, ExternalCard).join(ExternalCard).where(
        ExternalOperatorReview.actor_id == user.id,
        ExternalOperatorReview.state.in_(ACTIVE),
    )


async def current(db, user):
    require_operator(user)
    # Указатель хранится в БД: при перезапуске не теряем выбранную пачку.
    anchor = (select(ExternalOperatorReview.batch).join(
        ExternalBotDesk, ExternalBotDesk.card_id == ExternalOperatorReview.card_id,
    ).where(ExternalBotDesk.actor_id == user.id, ExternalOperatorReview.actor_id == user.id)
        .correlate(None).scalar_subquery())
    rows = (await db.execute(live_reviews(user).order_by(
        case((ExternalOperatorReview.state == "notify", 0), else_=1),
        case((ExternalOperatorReview.batch == anchor, 0), else_=1),
        ExternalOperatorReview.batch, ExternalOperatorReview.position,
    ))).all()
    for review, card in rows:
        wanted = "draft" if review.state == "review" else "published"
        if catalog.in_pilot(card) and card.status == wanted:
            return review, card
    return None


async def lock_operator(db, actor_id):
    # Позволяем поллеру читать только id/is_active, без права UPDATE на users.
    await db.scalar(select(func.pg_advisory_xact_lock(REVIEW_LOCK_NAMESPACE, actor_id)))


def ordered_candidates(stmt):
    return stmt.order_by(ExternalCard.lead_finder_touched.desc(), ExternalCard.announced_on.desc(), ExternalCard.id)


async def queue_preview(db, user, criterion=None, page=0, size=10):
    require_operator(user)
    stmt = open_cards()
    if criterion is not None:
        stmt = stmt.where(criterion)
    count = await db.scalar(select(func.count()).select_from(stmt.subquery()))
    page = min(page, max(0, (min(count, BATCH_SIZE) - 1) // size))
    cards = (await db.scalars(ordered_candidates(stmt).offset(page * size).limit(size))).all()
    return count, cards, page


async def unfinished_batches(db, user):
    require_operator(user)
    rows = (await db.execute(live_reviews(user).order_by(
        ExternalOperatorReview.batch, ExternalOperatorReview.position,
    ))).all()
    batches = {}
    for review, card in rows:
        if not catalog.in_pilot(card) or card.status != ("draft" if review.state == "review" else "published"):
            continue
        if review.batch not in batches:
            batches[review.batch] = [review, card, 0]
        batches[review.batch][2] += 1
    return batches


async def select_batch(db, user, pair):
    row = insert(ExternalBotDesk).values(actor_id=user.id, card_id=pair[1].id)
    await db.execute(row.on_conflict_do_update(
        index_elements=[ExternalBotDesk.actor_id], set_={"card_id": row.excluded.card_id},
    ))


async def switch_batch(db, user, expected, *, criterion=None, batch=None):
    require_operator(user)
    await lock_operator(db, user.id)
    previous = await current(db, user)
    if (previous[0].batch if previous else 0) != expected:
        return None, "Текущая пачка изменилась. Откройте очередь заново."
    if previous and previous[0].state == "notify":
        return None, "Сначала отметьте уведомление или снимите опубликованную анкету."
    if batch is not None:
        saved = (await unfinished_batches(db, user)).get(batch)
        if not saved:
            return None, "Пачка больше недоступна."
        pair = tuple(saved[:2])
    else:
        stmt = open_cards()
        if criterion is not None:
            stmt = stmt.where(criterion)
        pair = await allocate_batch(db, user, stmt)
        if not pair:
            return None, "Свободных анкет больше нет. Текущая пачка не изменилась."
    await select_batch(db, user, pair)
    return pair, ""


async def start_batch(db, user):
    require_operator(user)
    # Две команды одного оператора не открывают две пачки одновременно.
    await lock_operator(db, user.id)
    pair = await current(db, user)
    if pair:
        return pair
    return await allocate_batch(db, user, open_cards())


async def allocate_batch(db, user, candidates):
    cards = (await db.scalars(ordered_candidates(candidates).limit(BATCH_SIZE).with_for_update(skip_locked=True))).all()
    if not cards:
        return None
    batch = (await db.scalar(select(func.max(ExternalOperatorReview.batch))
                            .where(ExternalOperatorReview.actor_id == user.id)) or 0) + 1
    reviews = [ExternalOperatorReview(card_id=card.id, actor_id=user.id, batch=batch, position=index,
                                      state="review") for index, card in enumerate(cards, 1)]
    db.add_all(reviews)
    await db.flush()
    return reviews[0], cards[0]


async def assigned(db, user, card_id, *, state=None, lock=False):
    require_operator(user)
    if lock:
        await lock_operator(db, user.id)
    pair = await current(db, user)
    if not pair or pair[1].id != card_id or (state and pair[0].state != state):
        raise HTTPException(409, "Откройте текущую карточку дневного обзора")
    review, card = pair
    if lock:
        card = await catalog.get_card(db, card_id, lock=True)
        if card.status != ("draft" if review.state == "review" else "published"):
            raise HTTPException(409, "Статус карточки изменился")
    return review, card


async def transition(db, user, card_id, version, action, basis="", *, notice_possible=False):
    state = "notify" if action in {"written", "retract"} else "review"
    item, card = await assigned(db, user, card_id, state=state, lock=True)
    catalog.check_version(card, version)
    if action == "publish":
        if not notice_possible:
            raise HTTPException(422, "Подтвердите возможность и основание уведомить владельца")
        if card.category not in catalog.REVIEW_CATEGORIES or card.description == catalog.REVIEW_PLACEHOLDER:
            raise HTTPException(422, "Укажите специализацию и заполните описание")
        basis = catalog.require_basis(basis)
        card.status = "published"
        item.state = "notify"
        catalog.changed(db, card, "publish", user.id, basis, "telegram")
    elif action == "written":
        item.state = "notified"
        catalog.changed(db, card, "notified", user.id, "Оператор отметил отправку уведомления", "telegram")
    elif action == "retract":
        basis = catalog.require_basis(basis)
        card.status = "draft"
        item.state = "review"
        catalog.changed(db, card, "review_retract", user.id, basis, "telegram")
    elif action == "skip":
        basis = catalog.require_basis(basis)
        card.status = "skipped"
        item.state = "skipped"
        catalog.changed(db, card, "skip", user.id, basis, "telegram")
    else:
        raise HTTPException(409, "Действие недоступно")
    await db.flush()
    return item, card
