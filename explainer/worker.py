"""Continuous database-driven worker that processes pending .pptx uploads."""

import argparse
import asyncio
import json
import logging
from logging.handlers import TimedRotatingFileHandler
import os
from pathlib import Path
import threading
import time
from typing import Any, Callable
import uuid

from sqlalchemy import select, update

from db import (
    DEFAULT_DB_PATH,
    DEFAULT_LOGS_DIR,
    DEFAULT_OUTPUTS_DIR,
    DEFAULT_UPLOADS_DIR,
    Upload,
    UploadStatus,
    create_db_engine,
    create_session_factory,
    init_db,
    utc_now,
)
from .service import MissingApiKeyError, explain_presentation

logger = logging.getLogger("explainer.worker")


def configure_explainer_logging(logs_dir: Path) -> None:
    """Attach daily rotating log file (5-day retention) and console output."""
    component_log_dir = logs_dir / "explainer"
    component_log_dir.mkdir(parents=True, exist_ok=True)
    log_file = (component_log_dir / "explainer.log").resolve()

    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
    )

    explainer_logger = logging.getLogger("explainer")
    explainer_logger.setLevel(logging.INFO)
    explainer_logger.propagate = False

    has_matching_file_handler = False
    for handler in list(explainer_logger.handlers):
        if isinstance(handler, TimedRotatingFileHandler):
            if Path(handler.baseFilename).resolve() == log_file:
                has_matching_file_handler = True
            else:
                explainer_logger.removeHandler(handler)
                handler.close()

    if not has_matching_file_handler:
        file_handler = TimedRotatingFileHandler(
            filename=str(log_file),
            when="midnight",
            interval=1,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        explainer_logger.addHandler(file_handler)

    has_stream_handler = any(
        isinstance(handler, logging.StreamHandler)
        and not isinstance(handler, logging.FileHandler)
        for handler in explainer_logger.handlers
    )
    if not has_stream_handler:
        stream_handler = logging.StreamHandler()
        stream_handler.setFormatter(formatter)
        explainer_logger.addHandler(stream_handler)


class ExplainerWorker:
    """Polls the SQLite database for pending uploads and explains them."""

    def __init__(
        self,
        uploads_dir: str | Path | None = None,
        outputs_dir: str | Path | None = None,
        logs_dir: str | Path | None = None,
        db_path: str | Path | None = None,
        poll_interval: float = 10.0,
        model_name: str = "gemini-3.5-flash-lite",
        timeout: float = 30.0,
        max_concurrency: int = 3,
        max_retries: int = 3,
        explain_fn: Callable[..., Any] | None = None,
    ) -> None:
        self.uploads_dir = Path(
            uploads_dir
            or os.getenv("GEMINI_EXPLAINER_UPLOADS_DIR")
            or DEFAULT_UPLOADS_DIR
        ).resolve()
        self.outputs_dir = Path(
            outputs_dir
            or os.getenv("GEMINI_EXPLAINER_OUTPUTS_DIR")
            or DEFAULT_OUTPUTS_DIR
        ).resolve()
        self.logs_dir = Path(
            logs_dir or os.getenv("GEMINI_EXPLAINER_LOGS_DIR") or DEFAULT_LOGS_DIR
        ).resolve()
        self.db_path = Path(
            db_path or os.getenv("GEMINI_EXPLAINER_DB_PATH") or DEFAULT_DB_PATH
        ).resolve()

        self.poll_interval = poll_interval
        self.model_name = model_name
        self.timeout = timeout
        self.max_concurrency = max_concurrency
        self.max_retries = max_retries
        self._explain_fn = explain_fn or explain_presentation

        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        configure_explainer_logging(self.logs_dir)

        self.engine = create_db_engine(self.db_path)
        init_db(self.engine)
        self.SessionLocal = create_session_factory(self.engine)

    def close(self) -> None:
        """Dispose database connections cleanly."""
        self.engine.dispose()

    def get_pending_uploads(self) -> list[Upload]:
        """Return all pending uploads ordered oldest-first."""
        with self.SessionLocal() as session:
            return list(
                session.scalars(
                    select(Upload)
                    .where(Upload.status == UploadStatus.PENDING)
                    .order_by(Upload.upload_time.asc(), Upload.id.asc())
                ).all()
            )

    def reset_stale_processing_uploads(self) -> int:
        """Reset uploads left in 'processing' (e.g. after a crash) back to 'pending'."""
        with self.SessionLocal() as session:
            result = session.execute(
                update(Upload)
                .where(Upload.status == UploadStatus.PROCESSING)
                .values(
                    status=UploadStatus.PENDING,
                    finish_time=None,
                    error_message=None,
                )
            )
            session.commit()
            count = result.rowcount or 0
        if count:
            logger.warning(
                "Startup sweep reset %d stale 'processing' upload(s) back to 'pending'.",
                count,
            )
        return count

    def _resolve_upload_file(self, upload_record: Upload) -> Path:
        return upload_record.get_upload_path(self.uploads_dir)

    def _resolve_output_file(self, upload_record: Upload) -> Path:
        return upload_record.get_output_path(self.outputs_dir)

    def _write_output_atomically(
        self, upload_record: Upload, payload: list[dict[str, Any]]
    ) -> Path:
        """Write output JSON to a hidden temp file first, then atomically rename."""
        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        final_output = self._resolve_output_file(upload_record)
        temp_output = final_output.with_name(f".tmp_{final_output.name}")
        temp_output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temp_output, final_output)
        return final_output

    def process_upload(self, upload_uid: uuid.UUID) -> Path | None:
        """Process a single pending upload by UID and update its DB status."""
        start_time = time.perf_counter()

        with self.SessionLocal() as session:
            claim_result = session.execute(
                update(Upload)
                .where(
                    Upload.uid == upload_uid,
                    Upload.status == UploadStatus.PENDING,
                )
                .values(
                    status=UploadStatus.PROCESSING,
                    finish_time=None,
                    error_message=None,
                )
            )
            if claim_result.rowcount != 1:
                session.rollback()
                return None

            upload_record = session.scalar(
                select(Upload).where(Upload.uid == upload_uid)
            )
            if upload_record is None:
                session.rollback()
                return None
            original_filename = upload_record.filename
            input_path = self._resolve_upload_file(upload_record)
            session.commit()

        logger.info(
            "Starting processing | uid=%s | filename=%s",
            upload_uid,
            original_filename,
        )

        try:
            results, _ = asyncio.run(
                self._explain_fn(
                    pptx_path=input_path,
                    model_name=self.model_name,
                    timeout=self.timeout,
                    max_concurrency=self.max_concurrency,
                    max_retries=self.max_retries,
                    save_json=False,
                )
            )
        except MissingApiKeyError as exc:
            logger.error(
                "Missing GEMINI_API_KEY; returning upload to pending | uid=%s | filename=%s | error=%s",
                upload_uid,
                original_filename,
                exc,
            )
            with self.SessionLocal() as session:
                upload_record = session.scalar(
                    select(Upload).where(Upload.uid == upload_uid)
                )
                if upload_record is not None:
                    upload_record.status = UploadStatus.PENDING
                    upload_record.finish_time = None
                    upload_record.error_message = str(exc)
                    session.commit()
            return None
        except Exception as exc:
            logger.exception(
                "Error processing presentation | uid=%s | filename=%s | error=%s",
                upload_uid,
                original_filename,
                exc,
            )
            with self.SessionLocal() as session:
                upload_record = session.scalar(
                    select(Upload).where(Upload.uid == upload_uid)
                )
                if upload_record is not None:
                    upload_record.status = UploadStatus.FAILED
                    upload_record.finish_time = utc_now()
                    upload_record.error_message = str(exc)
                    session.commit()
            return None

        try:
            with self.SessionLocal() as session:
                upload_record = session.scalar(
                    select(Upload).where(Upload.uid == upload_uid)
                )
                if upload_record is None:
                    return None
                output_path = self._write_output_atomically(upload_record, results)
                upload_record.status = UploadStatus.DONE
                upload_record.finish_time = utc_now()
                upload_record.error_message = None
                session.commit()
        except Exception as exc:
            logger.exception(
                "Failed saving output JSON | uid=%s | filename=%s | error=%s",
                upload_uid,
                original_filename,
                exc,
            )
            with self.SessionLocal() as session:
                upload_record = session.scalar(
                    select(Upload).where(Upload.uid == upload_uid)
                )
                if upload_record is not None:
                    upload_record.status = UploadStatus.FAILED
                    upload_record.finish_time = utc_now()
                    upload_record.error_message = f"Failed saving output: {exc}"
                    session.commit()
            return None

        elapsed = time.perf_counter() - start_time
        logger.info(
            "Finished processing | uid=%s | filename=%s | slides=%d | duration=%.2fs",
            upload_uid,
            original_filename,
            len(results),
            elapsed,
        )
        return output_path

    def run_once(self) -> list[Path]:
        """Query pending uploads once and process each independently."""
        outputs: list[Path] = []
        for upload_record in self.get_pending_uploads():
            try:
                output_path = self.process_upload(upload_record.uid)
                if output_path is not None:
                    outputs.append(output_path)
            except Exception:
                logger.exception(
                    "Unexpected failure processing upload | uid=%s",
                    upload_record.uid,
                )
        return outputs

    def run_forever(self, stop_event: threading.Event | None = None) -> None:
        """Continuously poll the database until interrupted or stop_event is set."""
        logger.info(
            "Explainer worker started | db=%s | uploads=%s | outputs=%s | interval=%.1fs",
            self.db_path,
            self.uploads_dir,
            self.outputs_dir,
            self.poll_interval,
        )
        self.reset_stale_processing_uploads()
        try:
            while True:
                if stop_event is not None and stop_event.is_set():
                    break
                try:
                    self.run_once()
                except Exception:
                    logger.exception(
                        "Unexpected error during polling iteration; will retry next cycle."
                    )
                if stop_event is not None:
                    if stop_event.wait(self.poll_interval):
                        break
                else:
                    time.sleep(self.poll_interval)
        except KeyboardInterrupt:
            logger.info("Explainer worker interrupted by user. Shutting down.")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Run the continuous Gemini-Explainer background worker."
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=10.0,
        help="Polling interval in seconds between scans (default: 10.0).",
    )
    parser.add_argument(
        "--model",
        default="gemini-3.5-flash-lite",
        help="Gemini model name (default: gemini-3.5-flash-lite).",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=30.0,
        help="Per-slide request timeout in seconds (default: 30.0).",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=3,
        help="Maximum concurrent Gemini requests per presentation (default: 3).",
    )
    args = parser.parse_args(argv)

    worker = ExplainerWorker(
        poll_interval=args.interval,
        model_name=args.model,
        timeout=args.timeout,
        max_concurrency=args.concurrency,
    )
    try:
        worker.run_forever()
    finally:
        worker.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
