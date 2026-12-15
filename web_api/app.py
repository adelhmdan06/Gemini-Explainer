"""Flask Web API for uploading .pptx files and checking explanation status."""

from datetime import datetime, timezone
import json
import logging
from logging.handlers import TimedRotatingFileHandler
import os
from pathlib import Path
import re
from typing import Any
import uuid

from flask import Flask, jsonify, request

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UPLOADS_DIR = PROJECT_ROOT / "uploads"
DEFAULT_OUTPUTS_DIR = PROJECT_ROOT / "outputs"
DEFAULT_LOGS_DIR = PROJECT_ROOT / "logs"

TIMESTAMP_FMT = "%Y%m%dT%H%M%S%fZ"
UID_PATTERN = re.compile(r"^[0-9a-fA-F]{32}$")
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

    # Reuse existing handler if already pointing to log_file; otherwise replace stale ones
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


def _parse_upload_filename(filename: str) -> tuple[str, str, str] | None:
    """Split '<uid>__<timestamp>__<original_filename>' into (uid, iso_ts, original_name)."""
    parts = filename.split("__", 2)
    if len(parts) != 3:
        return None
    uid, raw_ts, original_name = parts
    try:
        dt = datetime.strptime(raw_ts, TIMESTAMP_FMT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return uid, dt.isoformat(), original_name


def _find_upload_by_uid(uploads_dir: Path, uid: str) -> Path | None:
    """Safely find an uploaded file matching a strict 32-hex UID."""
    if not UID_PATTERN.fullmatch(uid) or not uploads_dir.is_dir():
        return None
    for candidate in uploads_dir.glob(f"{uid}__*"):
        if candidate.is_file() and not candidate.name.startswith("."):
            return candidate
    return None


def create_app(
    uploads_dir: str | Path | None = None,
    outputs_dir: str | Path | None = None,
    logs_dir: str | Path | None = None,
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

    resolved_uploads.mkdir(parents=True, exist_ok=True)
    resolved_outputs.mkdir(parents=True, exist_ok=True)
    configure_web_logging(resolved_logs)

    app = Flask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = MAX_UPLOAD_BYTES
    app.config["UPLOADS_DIR"] = resolved_uploads
    app.config["OUTPUTS_DIR"] = resolved_outputs
    app.config["LOGS_DIR"] = resolved_logs

    logger = logging.getLogger("web_api")

    @app.errorhandler(413)
    def file_too_large(_err: Any) -> Any:
        return jsonify({"error": "Uploaded file exceeds the 50 MB size limit."}), 413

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

        resolved_uploads.mkdir(parents=True, exist_ok=True)

        uid = uuid.uuid4().hex
        now_utc = datetime.now(timezone.utc)
        timestamp_token = now_utc.strftime(TIMESTAMP_FMT)

        stored_name = f"{uid}__{timestamp_token}__{original_filename}"
        final_path = resolved_uploads / stored_name
        temp_path = resolved_uploads / f".tmp_{stored_name}"

        uploaded_file.save(temp_path)
        os.replace(temp_path, final_path)

        logger.info(
            "Saved upload | uid=%s | filename=%s | timestamp=%s",
            uid,
            original_filename,
            now_utc.isoformat(),
        )
        return jsonify({"uid": uid}), 200

    @app.get("/status/<uid>")
    def status(uid: str) -> Any:
        upload_path = _find_upload_by_uid(resolved_uploads, uid)
        if upload_path is None:
            logger.info("Status lookup | uid=%s | status=not found", uid)
            return (
                jsonify(
                    {
                        "status": "not found",
                        "filename": None,
                        "timestamp": None,
                        "explanation": None,
                    }
                ),
                404,
            )

        parsed = _parse_upload_filename(upload_path.name)
        if parsed is None:
            return (
                jsonify(
                    {
                        "status": "not found",
                        "filename": None,
                        "timestamp": None,
                        "explanation": None,
                    }
                ),
                404,
            )

        _, iso_timestamp, original_filename = parsed
        output_path = resolved_outputs / f"{upload_path.stem}.json"

        if output_path.is_file():
            try:
                explanation = json.loads(output_path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError) as exc:
                logger.error(
                    "Failed reading output JSON | uid=%s | error=%s", uid, exc
                )
                return (
                    jsonify(
                        {
                            "status": "error",
                            "filename": original_filename,
                            "timestamp": iso_timestamp,
                            "explanation": None,
                            "error": "Output JSON is unreadable.",
                        }
                    ),
                    500,
                )

            logger.info(
                "Status lookup | uid=%s | filename=%s | status=done",
                uid,
                original_filename,
            )
            return (
                jsonify(
                    {
                        "status": "done",
                        "filename": original_filename,
                        "timestamp": iso_timestamp,
                        "explanation": explanation,
                    }
                ),
                200,
            )

        logger.info(
            "Status lookup | uid=%s | filename=%s | status=pending",
            uid,
            original_filename,
        )
        return (
            jsonify(
                {
                    "status": "pending",
                    "filename": original_filename,
                    "timestamp": iso_timestamp,
                    "explanation": None,
                }
            ),
            200,
        )

    return app
