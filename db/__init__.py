"""Shared SQLAlchemy database package for Gemini-Explainer."""

from .database import (
    DEFAULT_DB_PATH,
    SessionLocal,
    create_db_engine,
    create_session_factory,
    engine,
    init_db,
    resolve_db_path,
    session_scope,
)
from .models import (
    Base,
    DEFAULT_LOGS_DIR,
    DEFAULT_OUTPUTS_DIR,
    DEFAULT_UPLOADS_DIR,
    PROJECT_ROOT,
    Upload,
    UploadStatus,
    User,
    ensure_utc,
    utc_now,
)

__all__ = [
    "Base",
    "DEFAULT_DB_PATH",
    "DEFAULT_LOGS_DIR",
    "DEFAULT_OUTPUTS_DIR",
    "DEFAULT_UPLOADS_DIR",
    "PROJECT_ROOT",
    "SessionLocal",
    "Upload",
    "UploadStatus",
    "User",
    "create_db_engine",
    "create_session_factory",
    "engine",
    "ensure_utc",
    "init_db",
    "resolve_db_path",
    "session_scope",
    "utc_now",
]
