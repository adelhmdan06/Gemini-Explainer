"""Flask Web API backed by SQLite + SQLAlchemy for .pptx uploads and status lookups."""

import json
import logging
from logging.handlers import TimedRotatingFileHandler
import os
from pathlib import Path
from typing import Any
import uuid

from flask import Flask, jsonify, request
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from db import (
    DEFAULT_DB_PATH,
    Upload,
    UploadStatus,
    User,
    create_db_engine,
    create_session_factory,
    ensure_utc,
    init_db,
    utc_now,
)
from .validation import validate_and_normalize_email

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UPLOADS_DIR = PROJECT_ROOT / "uploads"
DEFAULT_OUTPUTS_DIR = PROJECT_ROOT / "outputs"
DEFAULT_LOGS_DIR = PROJECT_ROOT / "logs"

MAX_UPLOAD_BYTES = 50 * 1024 * 1024  # 50 MB


def configure_web_logging(logs_dir: Path) -> None:
    """Attach daily rotating log file (5-day retention) and console output."""
    component_log_dir = logs_dir / "web_api"
    component_log_dir.mkdir(parents=True, exist_ok=True)
    log_file = (component_log_dir / "web_api.log").resolve()

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )

    loggers = [logging.getLogger("web_api"), logging.getLogger("werkzeug")]
    for target_logger in loggers:
        target_logger.setLevel(logging.INFO)
        target_logger.propagate = False

    shared_file_handler: TimedRotatingFileHandler | None = None
    for target_logger in loggers:
        for handler in list(target_logger.handlers):
            if isinstance(handler, TimedRotatingFileHandler):
                if Path(handler.baseFilename).resolve() == log_file:
                    shared_file_handler = handler
                else:
                    target_logger.removeHandler(handler)
                    handler.close()

    if shared_file_handler is None:
        shared_file_handler = TimedRotatingFileHandler(
            filename=str(log_file),
            when="midnight",
            interval=1,
            backupCount=5,
            encoding="utf-8",
        )
        shared_file_handler.setFormatter(formatter)

    shared_stream_handler: logging.StreamHandler | None = None
    for target_logger in loggers:
        for handler in target_logger.handlers:
            if (
                isinstance(handler, logging.StreamHandler)
                and not isinstance(handler, logging.FileHandler)
            ):
                shared_stream_handler = handler
                break
        if shared_stream_handler is not None:
            break

    if shared_stream_handler is None:
        shared_stream_handler = logging.StreamHandler()
        shared_stream_handler.setFormatter(formatter)

    for target_logger in loggers:
        if shared_file_handler not in target_logger.handlers:
            target_logger.addHandler(shared_file_handler)
        if shared_stream_handler not in target_logger.handlers:
            target_logger.addHandler(shared_stream_handler)


def _not_found_payload() -> dict[str, Any]:
    return {
        "uid": None,
        "status": "not found",
        "filename": None,
        "upload_time": None,
        "finish_time": None,
        "email": None,
        "error_message": None,
        "explanation": None,
    }


def _parse_uid(raw_uid: str) -> uuid.UUID | None:
    try:
        return uuid.UUID(raw_uid.strip())
    except (ValueError, AttributeError):
        return None


def create_app(
    uploads_dir: str | Path | None = None,
    outputs_dir: str | Path | None = None,
    logs_dir: str | Path | None = None,
    db_path: str | Path | None = None,
    check_email_deliverability: bool | None = None,
) -> Flask:
    """Create and configure the Flask Web API application."""
    resolved_uploads = Path(
        uploads_dir or os.getenv("GEMINI_EXPLAINER_UPLOADS_DIR") or DEFAULT_UPLOADS_DIR
    ).resolve()
    resolved_outputs = Path(
        outputs_dir or os.getenv("GEMINI_EXPLAINER_OUTPUTS_DIR") or DEFAULT_OUTPUTS_DIR
    ).resolve()
    resolved_logs = Path(
        logs_dir or os.getenv("GEMINI_EXPLAINER_LOGS_DIR") or DEFAULT_LOGS_DIR
    ).resolve()
    resolved_db = Path(
        db_path or os.getenv("GEMINI_EXPLAINER_DB_PATH") or DEFAULT_DB_PATH
    ).resolve()

    resolved_uploads.mkdir(parents=True, exist_ok=True)
    resolved_outputs.mkdir(parents=True, exist_ok=True)
    configure_web_logging(resolved_logs)

    db_engine = create_db_engine(resolved_db)
    init_db(db_engine)
    session_factory = create_session_factory(db_engine)

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    app.config["UPLOADS_DIR"] = resolved_uploads
    app.config["OUTPUTS_DIR"] = resolved_outputs
    app.config["LOGS_DIR"] = resolved_logs
    app.config["DB_PATH"] = resolved_db
    app.config["DB_ENGINE"] = db_engine
    app.config["SESSION_FACTORY"] = session_factory

    logger = logging.getLogger("web_api")

    @app.errorhandler(413)
    def file_too_large(_err: Any) -> Any:
        return jsonify({"error": "Uploaded file exceeds the 50 MB size limit."}), 413

    def _build_status_response(upload_record: Upload) -> Any:
        upload_dt = ensure_utc(upload_record.upload_time)
        finish_dt = ensure_utc(upload_record.finish_time)
        explanation: Any = None

        if upload_record.status == UploadStatus.DONE:
            output_path = resolved_outputs / f"{upload_record.uid}.json"
            if not output_path.is_file():
                logger.error(
                    "Missing output JSON for done upload | uid=%s", upload_record.uid
                )
                return (
                    jsonify(
                        {
                            "error": "Output JSON file is missing.",
                            "uid": str(upload_record.uid),
                            "status": upload_record.status,
                        }
                    ),
                    500,
                )
            try:
                explanation = json.loads(output_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                logger.error(
                    "Failed reading output JSON | uid=%s | error=%s",
                    upload_record.uid,
                    exc,
                )
                return (
                    jsonify(
                        {
                            "error": "Output JSON is unreadable.",
                            "uid": str(upload_record.uid),
                            "status": upload_record.status,
                        }
                    ),
                    500,
                )

        logger.info(
            "Status lookup | uid=%s | filename=%s | status=%s",
            upload_record.uid,
            upload_record.filename,
            upload_record.status,
        )
        return (
            jsonify(
                {
                    "uid": str(upload_record.uid),
                    "status": upload_record.status,
                    "filename": upload_record.filename,
                    "upload_time": upload_dt.isoformat() if upload_dt else None,
                    "finish_time": finish_dt.isoformat() if finish_dt else None,
                    "email": upload_record.user.email if upload_record.user else None,
                    "error_message": upload_record.error_message,
                    "explanation": explanation,
                }
            ),
            200,
        )

    @app.post("/upload")
    def upload() -> Any:
        if "file" not in request.files:
            return jsonify({"error": "Missing 'file' in form data."}), 400

        uploaded_file = request.files["file"]
        original_filename = Path(uploaded_file.filename or "").name.strip()

        if not original_filename:
            return jsonify({"error": "No file selected."}), 400

        if Path(original_filename).suffix.lower() != ".pptx":
            return jsonify({"error": "Only .pptx files are supported."}), 400

        raw_email = request.form.get("email")
        normalized_email: str | None = None
        if raw_email is not None and raw_email.strip() != "":
            try:
                normalized_email = validate_and_normalize_email(
                    raw_email,
                    check_deliverability=check_email_deliverability,
                )
            except ValueError as exc:
                return jsonify({"error": str(exc)}), 400

        resolved_uploads.mkdir(parents=True, exist_ok=True)

        uid = uuid.uuid4()
        now_utc = utc_now()
        final_path = resolved_uploads / f"{uid}.pptx"
        temp_path = resolved_uploads / f".tmp_{uid}.pptx"

        uploaded_file.save(temp_path)
        os.replace(temp_path, final_path)

        try:
            with session_factory() as session:
                user_record: User | None = None
                if normalized_email is not None:
                    user_record = session.scalar(
                        select(User).where(User.email == normalized_email)
                    )
                    if user_record is None:
                        user_record = User(email=normalized_email)
                        session.add(user_record)

                upload_record = Upload(
                    uid=uid,
                    filename=original_filename,
                    upload_time=now_utc,
                    status=UploadStatus.PENDING,
                    user=user_record,
                )
                session.add(upload_record)
                session.commit()
        except Exception:
            if final_path.exists():
                final_path.unlink(missing_ok=True)
            raise

        logger.info(
            "Saved upload | uid=%s | filename=%s | email=%s | upload_time=%s",
            uid,
            original_filename,
            normalized_email or "anonymous",
            now_utc.isoformat(),
        )
        return jsonify({"uid": str(uid)}), 200

    @app.get("/status/<uid>")
    def status_by_uid(uid: str) -> Any:
        parsed_uid = _parse_uid(uid)
        if parsed_uid is None:
            logger.info("Status lookup | uid=%s | status=not found", uid)
            return jsonify(_not_found_payload()), 404

        with session_factory() as session:
            upload_record = session.scalar(
                select(Upload)
                .options(selectinload(Upload.user))
                .where(Upload.uid == parsed_uid)
            )
            if upload_record is None:
                logger.info("Status lookup | uid=%s | status=not found", uid)
                return jsonify(_not_found_payload()), 404
            return _build_status_response(upload_record)

    @app.get("/status")
    def status_by_query() -> Any:
        raw_uid = (request.args.get("uid") or "").strip()
        raw_email = (request.args.get("email") or "").strip()
        raw_filename = (request.args.get("filename") or "").strip()

        if raw_uid:
            return status_by_uid(raw_uid)

        if not raw_email or not raw_filename:
            return (
                jsonify(
                    {
                        "error": (
                            "Provide either a UID (/status/<uid>) or both "
                            "'email' and 'filename' query parameters."
                        )
                    }
                ),
                400,
            )

        try:
            normalized_email = validate_and_normalize_email(
                raw_email,
                check_deliverability=False,
                allow_disposable=True,
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        with session_factory() as session:
            upload_record = session.scalar(
                select(Upload)
                .join(Upload.user)
                .options(selectinload(Upload.user))
                .where(
                    User.email == normalized_email,
                    Upload.filename == raw_filename,
                )
                .order_by(Upload.upload_time.desc(), Upload.id.desc())
                .limit(1)
            )
            if upload_record is None:
                logger.info(
                    "Status lookup | email=%s | filename=%s | status=not found",
                    normalized_email,
                    raw_filename,
                )
                return jsonify(_not_found_payload()), 404
            return _build_status_response(upload_record)

    @app.get("/history/<path:email>")
    def history(email: str) -> Any:
        try:
            normalized_email = validate_and_normalize_email(
                email,
                check_deliverability=False,
                allow_disposable=True,
            )
        except ValueError as exc:
            return jsonify({"error": str(exc)}), 400

        with session_factory() as session:
            user_record = session.scalar(
                select(User).where(User.email == normalized_email)
            )
            if user_record is None:
                return (
                    jsonify({"error": f"No user found for email '{normalized_email}'."}),
                    404,
                )

            uploads = session.scalars(
                select(Upload)
                .where(Upload.user_id == user_record.id)
                .order_by(Upload.upload_time.desc(), Upload.id.desc())
            ).all()

            logger.info(
                "History lookup | email=%s | count=%d",
                normalized_email,
                len(uploads),
            )
            return jsonify([item.to_summary_dict() for item in uploads]), 200

    return app
