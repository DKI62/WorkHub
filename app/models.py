from datetime import datetime
from enum import StrEnum

from sqlalchemy import CheckConstraint, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column as col

from .db import now


class State(StrEnum):
    AVAILABLE = "AVAILABLE"
    OFFERED = "OFFERED"
    IN_PROGRESS = "IN_PROGRESS"
    IN_REVIEW = "IN_REVIEW"
    REWORK = "REWORK"
    ACCEPTED = "ACCEPTED"
    CLOSED = "CLOSED"
    CANCELLED = "CANCELLED"


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    __table_args__ = (CheckConstraint("role in ('admin','executor')", name="user_role"),)
    id: Mapped[int] = col(primary_key=True)
    login: Mapped[str] = col(String(48), unique=True)
    name: Mapped[str] = col(String(100))
    password_hash: Mapped[str] = col(String(255))
    role: Mapped[str] = col(String(16))
    active: Mapped[bool] = col(default=True)


class LoginSession(Base):
    __tablename__ = "sessions"
    token_hash: Mapped[str] = col(String(64), primary_key=True)
    user_id: Mapped[int] = col(ForeignKey("users.id"), index=True)
    csrf: Mapped[str] = col(String(64))
    expires: Mapped[datetime]


class LoginAttempt(Base):
    __tablename__ = "login_attempts"
    key: Mapped[str] = col(String(64), primary_key=True)
    count: Mapped[int]
    deadline: Mapped[datetime]


class Invitation(Base):
    __tablename__ = "invitations"
    token_hash: Mapped[str] = col(String(64), primary_key=True)
    issuer_id: Mapped[int] = col(ForeignKey("users.id"))
    name: Mapped[str] = col(String(100))
    role: Mapped[str] = col(String(16))
    expires: Mapped[datetime]
    used_at: Mapped[datetime | None]


class Direction(Base):
    __tablename__ = "directions"
    id: Mapped[int] = col(primary_key=True)
    name: Mapped[str] = col(String(80), unique=True)
    active: Mapped[bool] = col(default=True)


class Order(Base):
    __tablename__ = "orders"
    __table_args__ = (
        UniqueConstraint("source", "external_id", name="order_source_external"),
        CheckConstraint("currency = 'USD' AND cost >= 0 AND reward >= 0 AND reward <= cost", name="order_money"),
        CheckConstraint("priority BETWEEN 0 AND 5", name="order_priority"),
        CheckConstraint("status in (" + ",".join(repr(s.value) for s in State) + ")", name="order_state"),
        CheckConstraint(
            "(status = 'OFFERED' AND reserved_by IS NOT NULL AND offer_until IS NOT NULL) OR "
            "(status != 'OFFERED' AND reserved_by IS NULL AND offer_until IS NULL)",
            name="order_reservation",
        ),
        CheckConstraint(
            "(status NOT IN ('AVAILABLE','OFFERED') OR assignee_id IS NULL) AND "
            "(status NOT IN ('IN_PROGRESS','IN_REVIEW','REWORK','ACCEPTED','CLOSED') OR assignee_id IS NOT NULL)",
            name="order_assignment",
        ),
    )
    id: Mapped[int] = col(primary_key=True)
    external_id: Mapped[str] = col(String(64))
    source: Mapped[str] = col(String(64))
    direction_id: Mapped[int] = col(ForeignKey("directions.id"), index=True)
    client: Mapped[str] = col(String(100))
    title: Mapped[str] = col(String(160))
    description: Mapped[str] = col(Text, default="")
    requirements: Mapped[str] = col(Text, default="")
    cost: Mapped[int]
    reward: Mapped[int]
    currency: Mapped[str] = col(String(3), default="USD")
    priority: Mapped[int] = col(default=0)
    status: Mapped[str] = col(String(16), default=State.AVAILABLE, index=True)
    assignee_id: Mapped[int | None] = col(ForeignKey("users.id"), index=True)
    reserved_by: Mapped[int | None] = col(ForeignKey("users.id"), unique=True)
    offer_until: Mapped[datetime | None]
    created_at: Mapped[datetime] = col(default=now)
    updated_at: Mapped[datetime] = col(default=now, onupdate=now)
    accepted_at: Mapped[datetime | None]


class Submission(Base):
    __tablename__ = "submissions"
    id: Mapped[int] = col(primary_key=True)
    order_id: Mapped[int] = col(ForeignKey("orders.id"), index=True)
    author_id: Mapped[int] = col(ForeignKey("users.id"))
    comment: Mapped[str] = col(Text)
    file_key: Mapped[str | None] = col(String(64), unique=True)
    file_name: Mapped[str | None] = col(String(120))
    file_type: Mapped[str | None] = col(String(32))
    created_at: Mapped[datetime] = col(default=now)


class Review(Base):
    __tablename__ = "reviews"
    id: Mapped[int] = col(primary_key=True)
    submission_id: Mapped[int] = col(ForeignKey("submissions.id"), unique=True)
    reviewer_id: Mapped[int] = col(ForeignKey("users.id"))
    outcome: Mapped[str] = col(String(16))
    reason: Mapped[str] = col(Text)
    created_at: Mapped[datetime] = col(default=now)


class Ledger(Base):
    __tablename__ = "ledger"
    __table_args__ = (
        CheckConstraint("currency = 'USD'", name="ledger_currency"),
        CheckConstraint(
            "(kind = 'adjustment' AND order_id IS NULL AND amount != 0) OR "
            "(kind IN ('full','partial') AND order_id IS NOT NULL AND amount >= 0)",
            name="ledger_kind",
        ),
    )
    id: Mapped[int] = col(primary_key=True)
    user_id: Mapped[int] = col(ForeignKey("users.id"), index=True)
    author_id: Mapped[int] = col(ForeignKey("users.id"))
    order_id: Mapped[int | None] = col(ForeignKey("orders.id"), unique=True)
    kind: Mapped[str] = col(String(16))
    amount: Mapped[int]
    currency: Mapped[str] = col(String(3), default="USD")
    reason: Mapped[str] = col(Text, default="")
    created_at: Mapped[datetime] = col(default=now, index=True)


class Payment(Base):
    __tablename__ = "payments"
    __table_args__ = (CheckConstraint("amount > 0 AND currency = 'USD'", name="payment_amount"),)
    id: Mapped[int] = col(primary_key=True)
    ledger_id: Mapped[int] = col(ForeignKey("ledger.id"), unique=True)
    author_id: Mapped[int] = col(ForeignKey("users.id"))
    amount: Mapped[int]
    currency: Mapped[str] = col(String(3), default="USD")
    created_at: Mapped[datetime] = col(default=now, index=True)


class Event(Base):
    __tablename__ = "events"
    id: Mapped[int] = col(primary_key=True)
    actor_id: Mapped[int | None] = col(ForeignKey("users.id"))
    order_id: Mapped[int | None] = col(ForeignKey("orders.id"), index=True)
    action: Mapped[str] = col(String(40))
    detail: Mapped[str] = col(Text, default="")
    created_at: Mapped[datetime] = col(default=now, index=True)

