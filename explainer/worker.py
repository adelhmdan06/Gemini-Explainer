"""Continuous background worker that processes newly uploaded .pptx presentations."""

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

from .service import explain_presentation

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_UPLOADS_DIR = PROJECT_ROOT / "uploads"
DEFAULT_OUTPUTS_DIR = PROJECT_ROOT / "outputs"
DEFAULT_LOGS_DIR = PROJECT_ROOT / "logs"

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


def _extract_metadata(upload_path: Path) -> tuple[str, str]:
    """Extract (uid, original_filename) from '<uid>__<timestamp>__<original_filename>'."""
    parts = upload_path.name.split("__", 2)
    if len(parts) == 3:
        return parts[0], parts[2]
    return upload_path.stem, upload_path.name


class ExplainerWorker:
    """Polls the uploads directory and explains unprocessed presentations."""

    def __init__(
        self,
        uploads_dir: str | Path | None = None,
        outputs_dir: str | Path | None = None,
        logs_dir: str | Path | None = None,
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

        self.poll_interval = poll_interval
        self.model_name = model_name
        self.timeout = timeout
        self.max_concurrency = max_concurrency
        self.max_retries = max_retries
        self._explain_fn = explain_fn or explain_presentation
        self._processed_names: set[str] = set()

        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        configure_explainer_logging(self.logs_dir)

    def get_unprocessed_files(self) -> list[Path]:
        """Return sorted .pptx files in uploads_dir without an existing output JSON."""
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.outputs_dir.mkdir(parents=True, exist_ok=True)

        pending: list[Path] = []
        for candidate in sorted(self.uploads_dir.iterdir()):
            if not candidate.is_file():
                continue
            if candidate.name.startswith((".", "~")):
                continue
            if candidate.suffix.lower() != ".pptx":
                continue
            if candidate.name in self._processed_names:
                continue

            expected_output = self.outputs_dir / f"{candidate.stem}.json"
            if expected_output.exists():
                self._processed_names.add(candidate.name)
                continue

            pending.append(candidate)
        return pending

    def _write_output_atomically(
        self, upload_path: Path, payload: list[dict[str, Any]]
    ) -> Path:
        """Write output JSON to a hidden temp file first, then atomically rename."""
        self.outputs_dir.mkdir(parents=True, exist_ok=True)
        final_output = self.outputs_dir / f"{upload_path.stem}.json"
        temp_output = self.outputs_dir / f".tmp_{upload_path.stem}.json"
        temp_output.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        os.replace(temp_output, final_output)
        return final_output

    def process_file(self, upload_path: Path) -> Path | None:
        """Process a single presentation and save its explanation JSON to outputs_dir."""
        uid, original_filename = _extract_metadata(upload_path)
        start_time = time.perf_counter()

        logger.info(
            "Starting processing | uid=%s | filename=%s",
            uid,
            original_filename,
        )

        try:
            results, _ = asyncio.run(
                self._explain_fn(
                    pptx_path=upload_path,
                    model_name=self.model_name,
                    timeout=self.timeout,
                    max_concurrency=self.max_concurrency,
                    max_retries=self.max_retries,
                    save_json=False,
                )
            )
        except EnvironmentError as exc:
            logger.error(
                "Configuration error; leaving upload pending for retry | uid=%s | filename=%s | error=%s",
                uid,
                original_filename,
                exc,
            )
            return None
        except Exception as exc:
            logger.exception(
                "Error processing presentation | uid=%s | filename=%s | error=%s",
                uid,
                original_filename,
                exc,
            )
            results = [
                {
                    "slide_number": 0,
                    "title": original_filename,
                    "status": "error",
                    "error": str(exc),
                }
            ]

        output_path = self._write_output_atomically(upload_path, results)
        self._processed_names.add(upload_path.name)

        elapsed = time.perf_counter() - start_time
        logger.info(
            "Finished processing | uid=%s | filename=%s | slides=%d | duration=%.2fs",
            uid,
            original_filename,
            len(results),
            elapsed,
        )
        return output_path

    def run_once(self) -> list[Path]:
        """Scan uploads_dir once and process all newly discovered presentations."""
        outputs: list[Path] = []
        for upload_path in self.get_unprocessed_files():
            output_path = self.process_file(upload_path)
            if output_path is not None:
                outputs.append(output_path)
        return outputs

    def run_forever(self, stop_event: threading.Event | None = None) -> None:
        """Continuously poll uploads_dir until interrupted or stop_event is set."""
        logger.info(
            "Explainer worker started | uploads=%s | outputs=%s | interval=%.1fs",
            self.uploads_dir,
            self.outputs_dir,
            self.poll_interval,
        )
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
    worker.run_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
