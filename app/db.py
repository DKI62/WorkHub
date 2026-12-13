from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from os import environ
from pathlib import Path

from sqlalchemy import URL, create_engine, event, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


@dataclass(frozen=True)
class Settings:
    data: Path = field(default_factory=lambda: Path(environ.get("WORKHUB_DATA", "var")).resolve())
    timezone: str = field(default_factory=lambda: environ.get("WORKHUB_REPORT_TZ", "Europe/Moscow"))
    offer_seconds: int = field(default_factory=lambda: int(environ.get("WORKHUB_OFFER_SECONDS", "300")))
    partial_bps: int = field(default_factory=lambda: int(environ.get("WORKHUB_PARTIAL_BPS", "5000")))

    def __post_init__(self) -> None:
        if not 1 <= self.partial_bps < 10000 or self.offer_seconds < 1:
            raise ValueError("Invalid offer or partial payment configuration")

    @property
    def url(self) -> URL:
        return URL.create("sqlite", database=str(self.data / "workhub.sqlite3"))


class Problem(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


def database(settings: Settings) -> sessionmaker[Session]:
    settings.data.mkdir(parents=True, exist_ok=True)
    engine = create_engine(settings.url)

    @event.listens_for(engine, "connect")
    def configure(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA busy_timeout=5000")
        connection.execute("PRAGMA journal_mode=WAL")

    return sessionmaker(engine, expire_on_commit=False)


@contextmanager
def write(db: Session) -> Iterator[None]:
    try:
        with db.begin():
            if db.get_bind().dialect.name == "sqlite":
                # Reserve the SQLite write lock before reading state or balances.
                db.execute(text("BEGIN IMMEDIATE"))
            yield
    except OperationalError as error:
        if "locked" in str(error.orig).lower():
            raise Problem(409, "База занята, повторите действие") from error
        raise

