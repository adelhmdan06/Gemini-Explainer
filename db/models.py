"""SQLAlchemy 2.0 ORM models for Users and Uploads."""

from datetime import datetime, timezone
import os
from pathlib import Path
from typing import Any
import uuid

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Integer, String, Text, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UPLOADS_DIR = PROJECT_ROOT / "uploads"
DEFAULT_OUTPUTS_DIR = PROJECT_ROOT / "outputs"
DEFAULT_LOGS_DIR = PROJECT_ROOT / "logs"


class UploadStatus:
    """Lifecycle states for an uploaded presentation."""

    PENDING = "pending"
    PROCESSING = "processing"
    DONE = "done"
    FAILED = "failed"

    ALL = (PENDING, PROCESSING, DONE, FAILED)
    TERMINAL = (DONE, FAILED)


def utc_now() -> datetime:
    """Return the current timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


def ensure_utc(dt: datetime | None) -> datetime | None:
    """Attach UTC tzinfo when SQLite returns a naive datetime."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


class Base(DeclarativeBase):
    """Declarative base for all Stage 3 ORM models."""


class User(Base):
    """Represents a user identified by a unique email address."""

    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False, index=True)

    uploads: Mapped[list["Upload"]] = relationship(
        back_populates="user",
        cascade="all, delete-orphan",
        passive_deletes=True,
    )

    def __repr__(self) -> str:
        return f"User(id={self.id!r}, email={self.email!r})"


class Upload(Base):
    """Represents an uploaded .pptx file and its processing metadata."""

    __tablename__ = "uploads"
    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'processing', 'done', 'failed')",
            name="ck_uploads_valid_status",
        ),
        CheckConstraint(
            "(status IN ('done', 'failed') AND finish_time IS NOT NULL) "
            "OR (status IN ('pending', 'processing') AND finish_time IS NULL)",
            name="ck_uploads_finish_time_matches_status",
        ),
        CheckConstraint(
            "finish_time IS NULL OR finish_time >= upload_time",
            name="ck_uploads_finish_time_after_upload",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    uid: Mapped[uuid.UUID] = mapped_column(
        Uuid(as_uuid=True),
        unique=True,
        nullable=False,
        index=True,
        default=uuid.uuid4,
    )
    filename: Mapped[str] = mapped_column(String(255), nullable=False)
    upload_time: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        nullable=False,
        default=utc_now,
    )
    finish_time: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        nullable=True,
        default=None,
    )
    status: Mapped[str] = mapped_column(
        String(32),
        nullable=False,
        default=UploadStatus.PENDING,
        index=True,
    )
    error_message: Mapped[str | None] = mapped_column(
        Text,
        nullable=True,
        default=None,
    )
    user_id: Mapped[int | None] = mapped_column(
        Integer,
        ForeignKey("users.id", ondelete="CASCADE"),
        nullable=True,
        index=True,
    )

    user: Mapped[User | None] = relationship(back_populates="uploads")

    def get_upload_path(self, uploads_dir: str | Path | None = None) -> Path:
        """Compute the filesystem path of the uploaded .pptx file."""
        base_dir = Path(
            uploads_dir
            or os.getenv("GEMINI_EXPLAINER_UPLOADS_DIR")
            or DEFAULT_UPLOADS_DIR
        ).resolve()
        return base_dir / f"{self.uid}.pptx"

    def get_output_path(self, outputs_dir: str | Path | None = None) -> Path:
        """Compute the filesystem path of the generated explanation JSON."""
        base_dir = Path(
            outputs_dir
            or os.getenv("GEMINI_EXPLAINER_OUTPUTS_DIR")
            or DEFAULT_OUTPUTS_DIR
        ).resolve()
        return base_dir / f"{self.uid}.json"

    @property
    def upload_path(self) -> Path:
        """Compute the default filesystem path of the uploaded .pptx file."""
        return self.get_upload_path()

    @property
    def output_path(self) -> Path:
        """Compute the default filesystem path of the generated explanation JSON."""
        return self.get_output_path()

    @property
    def is_done(self) -> bool:
        """Return True when explanation processing succeeded."""
        return self.status == UploadStatus.DONE

    @property
    def is_failed(self) -> bool:
        """Return True when explanation processing failed."""
        return self.status == UploadStatus.FAILED

    @property
    def is_terminal(self) -> bool:
        """Return True when processing reached a final state (done or failed)."""
        return self.status in UploadStatus.TERMINAL

    @property
    def processing_duration(self) -> float | None:
        """Return elapsed seconds from upload_time to finish_time, or None if unfinished."""
        start = ensure_utc(self.upload_time)
        end = ensure_utc(self.finish_time)
        if start is None or end is None:
            return None
        return round(max(0.0, (end - start).total_seconds()), 3)

    def to_summary_dict(self) -> dict[str, Any]:
        """Serialize brief upload metadata for history/summary responses."""
        upload_dt = ensure_utc(self.upload_time)
        finish_dt = ensure_utc(self.finish_time)
        return {
            "uid": str(self.uid),
            "filename": self.filename,
            "upload_time": upload_dt.isoformat() if upload_dt else None,
            "finish_time": finish_dt.isoformat() if finish_dt else None,
            "status": self.status,
            "error_message": self.error_message,
            "processing_duration": self.processing_duration,
        }

    def __repr__(self) -> str:
        return (
            f"Upload(id={self.id!r}, uid={str(self.uid)!r}, "
            f"filename={self.filename!r}, status={self.status!r})"
        )
