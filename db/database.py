"""Database connection, engine setup, and session management for SQLite."""

from collections.abc import Iterator
from contextlib import contextmanager
import os
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from .models import Base

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_DB_PATH = PROJECT_ROOT / "db" / "explainer.db"


def resolve_db_path(db_path: str | Path | None = None) -> Path:
    """Resolve the absolute SQLite file path independent of working directory."""
    target = Path(
        db_path or os.getenv("GEMINI_EXPLAINER_DB_PATH") or DEFAULT_DB_PATH
    ).resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    return target


def _configure_sqlite_connection(dbapi_connection: Any, _connection_record: Any) -> None:
    """Enforce foreign keys and enable WAL mode for concurrent API/worker access."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA busy_timeout=5000")
    finally:
        cursor.close()


def create_db_engine(db_path: str | Path | None = None) -> Engine:
    """Create a configured SQLAlchemy Engine targeting the SQLite DB file."""
    resolved_path = resolve_db_path(db_path)
    db_engine = create_engine(
        f"sqlite:///{resolved_path.as_posix()}",
        future=True,
        connect_args={"timeout": 15.0},
    )
    event.listen(db_engine, "connect", _configure_sqlite_connection)
    return db_engine


def create_session_factory(db_engine: Engine) -> sessionmaker[Session]:
    """Create a sessionmaker bound to the given Engine."""
    return sessionmaker(bind=db_engine, expire_on_commit=False, future=True)


def init_db(db_engine: Engine | None = None, *, drop_existing: bool = False) -> None:
    """Create all ORM tables (optionally dropping existing ones first)."""
    target_engine = db_engine or engine
    if drop_existing:
        Base.metadata.drop_all(bind=target_engine)
    Base.metadata.create_all(bind=target_engine)


# Default module-level engine and session factory for direct imports
engine = create_db_engine()
SessionLocal = create_session_factory(engine)


@contextmanager
def session_scope(
    session_factory: sessionmaker[Session] | None = None,
) -> Iterator[Session]:
    """Provide a transactional scope that always closes its session."""
    factory = session_factory or SessionLocal
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()
