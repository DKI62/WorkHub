from datetime import datetime, timedelta

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, aliased, defer

from ..db import Problem, now, write
from ..models import Direction, Event, Ledger, Order, Review, State, Submission, User
from ..schemas import OrderInput, ReviewInput
from ..security import Identity


def utc(value: datetime | None) -> str | None:
    return value.isoformat(timespec="seconds") + "Z" if value else None


def event(db: Session, action: str, *, actor: int | None = None,
          order: int | None = None, detail: str = "") -> None:
    db.add(Event(actor_id=actor, order_id=order, action=action, detail=detail))


def release_expired(db: Session, timestamp: datetime) -> None:
    expired = db.execute(
        update(Order).where(Order.status == State.OFFERED, Order.offer_until <= timestamp)
        .values(status=State.AVAILABLE, reserved_by=None, offer_until=None)
        .returning(Order.id)
    ).scalars().all()
    for order_id in expired:
        event(db, "offer_expired", order=order_id)


def reap(db: Session) -> None:
    with db.begin():
        expired = db.scalar(select(Order.id).where(
            Order.status == State.OFFERED, Order.offer_until <= now()).limit(1))
    if expired is not None:
        with write(db):
            release_expired(db, now())


def visibility(actor: Identity):
    return or_(Order.status == State.AVAILABLE, Order.assignee_id == actor.id,
               Order.reserved_by == actor.id)


def visible(order: Order | None, actor: Identity) -> Order:
    if order is None or (actor.role != "admin" and order.status != State.AVAILABLE
                         and actor.id not in (order.assignee_id, order.reserved_by)):
        raise Problem(404, "Заказ не найден")
    return order


def serialize(order: Order, direction: str = "", assignee: str | None = None, *, summary: bool = False) -> dict:
    data = {
        "id": order.id, "external_id": order.external_id, "source": order.source,
        "direction_id": order.direction_id, "direction": direction, "client": order.client,
        "title": order.title,
        "cost": order.cost, "reward": order.reward, "currency": order.currency,
        "priority": order.priority, "status": order.status, "assignee_id": order.assignee_id,
        "assignee": assignee, "created_at": utc(order.created_at), "updated_at": utc(order.updated_at),
        "accepted_at": utc(order.accepted_at), "offer_until": utc(order.offer_until),
    }
    if not summary:
        data.update(description=order.description, requirements=order.requirements)
    return data


def listing(db: Session, actor: Identity, query: str, status: State | None,
            mine: bool, direction: int | None) -> list[dict]:
    reap(db)
    assignee = aliased(User)
    statement = (select(Order, Direction.name, assignee.name).join(Direction)
                 .options(defer(Order.description), defer(Order.requirements))
                 .outerjoin(assignee, assignee.id == Order.assignee_id))
    if actor.role != "admin":
        statement = statement.where(visibility(actor))
    if mine:
        statement = statement.where(Order.assignee_id == actor.id)
    if status:
        statement = statement.where(Order.status == status)
    if direction:
        statement = statement.where(Order.direction_id == direction)
    rows = db.execute(statement.order_by(Order.priority.desc(), Order.id.desc()))
    terms = query.casefold().split()
    result = []
    for order, label, owner in rows:
        searchable = f"{order.title} {order.external_id} {order.client} {label} {owner or ''}".casefold()
        if all(term in searchable for term in terms):
            result.append(serialize(order, label, owner, summary=True))
    return result


def details(db: Session, actor: Identity, order_id: int) -> dict:
    reap(db)
    order = visible(db.get(Order, order_id), actor)
    direction = db.get(Direction, order.direction_id)
    assignee = db.get(User, order.assignee_id) if order.assignee_id else None
    result = serialize(order, direction.name, assignee.name if assignee else None)
    result["submissions"] = []
    result["history"] = []
    if actor.role == "admin" or order.assignee_id == actor.id:
        rows = db.execute(select(Submission, Review).outerjoin(Review).where(
            Submission.order_id == order_id).order_by(Submission.id.desc()))
        result["submissions"] = [{
            "id": sub.id, "comment": sub.comment, "file_name": sub.file_name,
            "created_at": utc(sub.created_at),
            "review": {"outcome": review.outcome, "reason": review.reason} if review else None,
        } for sub, review in rows]
        result["history"] = [{
            "action": entry.action, "detail": entry.detail, "created_at": utc(entry.created_at)
        } for entry in db.scalars(select(Event).where(Event.order_id == order_id).order_by(Event.id.desc()))]
    return result


def save(db: Session, actor: Identity, data: OrderInput, order_id: int | None = None) -> dict:
    actor.admin()
    with write(db):
        direction = db.get(Direction, data.direction_id)
        order = db.get(Order, order_id) if order_id is not None else None
        if order_id is not None and order is None:
            raise Problem(404, "Заказ не найден")
        if order and order.status != State.AVAILABLE:
            raise Problem(409, "Редактировать можно свободный заказ")
        if direction is None or not direction.active:
            raise Problem(409, "Направление недоступно")
        source = order.source if order else "manual"
        if db.scalar(select(Order.id).where(Order.source == source, Order.external_id == data.external_id,
                                            Order.id != (order_id or 0))):
            raise Problem(409, "Заказ с таким внешним номером уже есть")
        if order is None:
            order = Order(source=source, **data.model_dump())
            db.add(order)
            db.flush()
        else:
            for key, value in data.model_dump().items():
                setattr(order, key, value)
        event(db, "order_edited" if order_id else "order_created", actor=actor.id, order=order.id)
    return serialize(order, direction.name)


def claim(db: Session, actor: Identity, order_id: int) -> None:
    actor.executor()
    with write(db):
        release_expired(db, now())
        acquired = db.execute(update(Order).where(
            Order.id == order_id, Order.status == State.AVAILABLE, Order.assignee_id.is_(None)
        ).values(status=State.IN_PROGRESS, assignee_id=actor.id))
        if acquired.rowcount != 1:
            raise Problem(409, "Заказ уже недоступен")
        event(db, "order_claimed", actor=actor.id, order=order_id)


def offer(db: Session, actor: Identity, seconds: int) -> int | None:
    actor.executor()
    with write(db):
        timestamp = now()
        release_expired(db, timestamp)
        existing = db.scalar(select(Order.id).where(Order.reserved_by == actor.id))
        if existing is not None:
            return existing
        recently_declined = select(Event.order_id).where(
            Event.actor_id == actor.id, Event.action == "offer_declined",
            Event.created_at > timestamp - timedelta(seconds=seconds), Event.order_id.is_not(None),
        )
        candidate = (select(Order.id).join(Direction).where(
            Order.status == State.AVAILABLE, Direction.active.is_(True),
            Order.id.not_in(recently_declined))
            .order_by(Order.priority.desc(), Order.created_at, Order.id).limit(1).scalar_subquery())
        reserved = db.execute(update(Order).where(
            Order.id == candidate, Order.status == State.AVAILABLE, Order.assignee_id.is_(None)
        ).values(status=State.OFFERED, reserved_by=actor.id,
                 offer_until=timestamp + timedelta(seconds=seconds)).returning(Order.id)).scalar_one_or_none()
        if reserved is not None:
            event(db, "offer_created", actor=actor.id, order=reserved)
        return reserved


def offer_decision(db: Session, actor: Identity, order_id: int, accept: bool) -> None:
    actor.executor()
    with write(db):
        changed = db.execute(update(Order).where(
            Order.id == order_id, Order.status == State.OFFERED,
            Order.reserved_by == actor.id, Order.offer_until > now()
        ).values(status=State.IN_PROGRESS if accept else State.AVAILABLE,
                 assignee_id=actor.id if accept else None, reserved_by=None, offer_until=None))
        if changed.rowcount != 1:
            raise Problem(409, "Предложение недоступно или истекло")
        event(db, "offer_accepted" if accept else "offer_declined", actor=actor.id, order=order_id)


def release(db: Session, actor: Identity, order_id: int, reason: str) -> None:
    actor.executor()
    with write(db):
        order = visible(db.get(Order, order_id), actor)
        if order.assignee_id != actor.id or order.status != State.IN_PROGRESS:
            raise Problem(409, "Отказаться можно только от своего заказа до отправки результата")
        order.status = State.AVAILABLE
        order.assignee_id = None
        event(db, "order_released", actor=actor.id, order=order_id, detail=reason)


def submit(db: Session, actor: Identity, order_id: int, comment: str, attachment: dict) -> None:
    actor.executor()
    with write(db):
        order = visible(db.get(Order, order_id), actor)
        if order.assignee_id != actor.id or order.status not in (State.IN_PROGRESS, State.REWORK):
            raise Problem(409, "Заказ нельзя отправить на проверку")
        order.status = State.IN_REVIEW
        db.add(Submission(order_id=order_id, author_id=actor.id, comment=comment, **attachment))
        event(db, "result_submitted", actor=actor.id, order=order_id)


def review(db: Session, actor: Identity, order_id: int, data: ReviewInput, partial_bps: int) -> None:
    actor.admin()
    with write(db):
        order = visible(db.get(Order, order_id), actor)
        if order.status != State.IN_REVIEW:
            raise Problem(409, "Заказ больше не на проверке")
        submission = db.scalar(select(Submission).where(Submission.order_id == order_id)
                               .order_by(Submission.id.desc()).limit(1))
        if submission is None:
            raise Problem(409, "Результат пока не отправлен")
        order.status = {
            "full": State.ACCEPTED, "partial": State.ACCEPTED,
            "rework": State.REWORK, "rejected": State.CANCELLED,
        }[data.outcome]
        timestamp = now()
        db.add(Review(submission_id=submission.id, reviewer_id=actor.id, outcome=data.outcome,
                      reason=data.reason, created_at=timestamp))
        if order.status == State.ACCEPTED:
            order.accepted_at = timestamp
            amount = (order.reward if data.outcome == "full"
                      else (order.reward * partial_bps + 5000) // 10000)
            db.add(Ledger(user_id=order.assignee_id, author_id=actor.id, order_id=order_id,
                          kind=data.outcome, amount=amount, reason=data.reason, created_at=timestamp))
        event(db, f"review_{data.outcome}", actor=actor.id, order=order_id, detail=data.reason)


def finish(db: Session, actor: Identity, order_id: int, *, close: bool, reason: str = "") -> None:
    actor.admin()
    with write(db):
        order = visible(db.get(Order, order_id), actor)
        states = (State.ACCEPTED,) if close else (State.AVAILABLE, State.IN_PROGRESS, State.REWORK)
        if order.status not in states:
            raise Problem(409, "Действие недоступно в текущем статусе")
        order.status = State.CLOSED if close else State.CANCELLED
        event(db, "order_closed" if close else "order_cancelled", actor=actor.id, order=order_id, detail=reason)
