"""Stage 2 fixture-based component and end-to-end system tests."""

from datetime import datetime
import logging
from logging.handlers import TimedRotatingFileHandler
from pathlib import Path
import socket
import threading
from typing import Any

import pytest
import requests
from werkzeug.serving import make_server

from explainer.worker import (
    DEFAULT_OUTPUTS_DIR as EXPLAINER_OUTPUTS_DIR,
    DEFAULT_UPLOADS_DIR as EXPLAINER_UPLOADS_DIR,
    ExplainerWorker,
)
from gemini_explainer_client import ExplainerClient, Status
from web_api.app import (
    DEFAULT_OUTPUTS_DIR as WEB_OUTPUTS_DIR,
    DEFAULT_UPLOADS_DIR as WEB_UPLOADS_DIR,
    create_app,
)

DEMO_PPTX = Path(__file__).resolve().parent / "demo.pptx"


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture
def workspace_dirs(tmp_path: Path) -> dict[str, Path]:
    """Provide isolated uploads, outputs, and logs directories per test."""
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    logs = tmp_path / "logs"
    uploads.mkdir()
    outputs.mkdir()
    logs.mkdir()
    return {"uploads": uploads, "outputs": outputs, "logs": logs}


@pytest.fixture
def api_server(workspace_dirs: dict[str, Path]):
    """Run the Flask Web API on a free local port."""
    app = create_app(
        uploads_dir=workspace_dirs["uploads"],
        outputs_dir=workspace_dirs["outputs"],
        logs_dir=workspace_dirs["logs"],
    )
    port = _get_free_port()
    server = make_server("127.0.0.1", port, app)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    yield f"http://127.0.0.1:{port}"

    server.shutdown()
    thread.join(timeout=5.0)


@pytest.fixture
def fake_explain_fn():
    """Deterministic async stub replacing live Gemini API calls."""
    calls: list[Path] = []

    async def _stub_explain(
        pptx_path: Path,
        model_name: str = "gemini-3.5-flash-lite",
        timeout: float = 30.0,
        max_concurrency: int = 3,
        max_retries: int = 3,
        save_json: bool = False,
    ) -> tuple[list[dict[str, Any]], Path | None]:
        calls.append(Path(pptx_path))
        return (
            [
                {
                    "slide_number": 1,
                    "title": "Demo Slide",
                    "status": "success",
                    "explanation": "Stubbed slide explanation.",
                }
            ],
            None,
        )

    _stub_explain.calls = calls  # type: ignore[attr-defined]
    return _stub_explain


@pytest.fixture
def running_explainer(workspace_dirs: dict[str, Path], fake_explain_fn):
    """Run ExplainerWorker continuously in a background thread."""
    worker = ExplainerWorker(
        uploads_dir=workspace_dirs["uploads"],
        outputs_dir=workspace_dirs["outputs"],
        logs_dir=workspace_dirs["logs"],
        poll_interval=0.1,
        explain_fn=fake_explain_fn,
    )
    stop_event = threading.Event()
    thread = threading.Thread(
        target=worker.run_forever,
        args=(stop_event,),
        daemon=True,
    )
    thread.start()

    yield worker, fake_explain_fn

    stop_event.set()
    thread.join(timeout=5.0)


def test_upload_returns_uid_and_saves_timestamped_file(
    api_server: str,
    workspace_dirs: dict[str, Path],
) -> None:
    client = ExplainerClient(base_url=api_server)
    uid = client.upload(DEMO_PPTX)

    assert isinstance(uid, str)
    assert len(uid) == 32

    saved_files = list(workspace_dirs["uploads"].iterdir())
    assert len(saved_files) == 1
    parts = saved_files[0].name.split("__", 2)
    assert len(parts) == 3
    assert parts[0] == uid
    assert parts[2] == "demo.pptx"
    datetime.strptime(parts[1], "%Y%m%dT%H%M%S%fZ")


def test_upload_rejects_non_pptx_file(api_server: str, tmp_path: Path) -> None:
    bad_file = tmp_path / "notes.txt"
    bad_file.write_text("not a presentation", encoding="utf-8")
    client = ExplainerClient(base_url=api_server)

    with pytest.raises(requests.HTTPError) as exc_info:
        client.upload(bad_file)

    assert exc_info.value.response is not None
    assert exc_info.value.response.status_code == 400


def test_status_returns_pending_right_after_upload(api_server: str) -> None:
    client = ExplainerClient(base_url=api_server)
    uid = client.upload(DEMO_PPTX)

    status = client.status(uid)

    assert isinstance(status, Status)
    assert status.status == "pending"
    assert status.is_done() is False
    assert status.is_pending() is True
    assert status.filename == "demo.pptx"
    assert isinstance(status.timestamp, datetime)
    assert status.explanation is None


def test_client_raises_error_when_uid_not_found(api_server: str) -> None:
    client = ExplainerClient(base_url=api_server)

    with pytest.raises(requests.HTTPError) as exc_info:
        client.status("00000000000000000000000000000000")

    assert exc_info.value.response is not None
    assert exc_info.value.response.status_code == 404
    body = exc_info.value.response.json()
    assert body["status"] == "not found"


def test_explainer_only_processes_new_files(
    api_server: str,
    workspace_dirs: dict[str, Path],
    fake_explain_fn,
) -> None:
    client = ExplainerClient(base_url=api_server)
    client.upload(DEMO_PPTX)

    worker = ExplainerWorker(
        uploads_dir=workspace_dirs["uploads"],
        outputs_dir=workspace_dirs["outputs"],
        logs_dir=workspace_dirs["logs"],
        poll_interval=0.1,
        explain_fn=fake_explain_fn,
    )

    first_run = worker.run_once()
    second_run = worker.run_once()

    assert len(first_run) == 1
    assert len(second_run) == 0
    assert len(fake_explain_fn.calls) == 1


def test_end_to_end_upload_process_and_status_done(
    api_server: str,
    running_explainer,
) -> None:
    client = ExplainerClient(base_url=api_server)
    uid = client.upload(DEMO_PPTX)

    result = client.wait_for_completion(uid, poll_interval=0.1, max_wait=5.0)

    assert result.is_done() is True
    assert result.status == "done"
    assert result.filename == "demo.pptx"
    assert isinstance(result.timestamp, datetime)
    assert isinstance(result.explanation, list)
    assert len(result.explanation) == 1
    assert result.explanation[0]["status"] == "success"


def test_separate_daily_rotating_logs_and_shared_default_dirs(
    api_server: str,
    running_explainer,
    workspace_dirs: dict[str, Path],
) -> None:
    assert WEB_UPLOADS_DIR == EXPLAINER_UPLOADS_DIR
    assert WEB_OUTPUTS_DIR == EXPLAINER_OUTPUTS_DIR
    assert WEB_UPLOADS_DIR.is_absolute()

    client = ExplainerClient(base_url=api_server)
    uid = client.upload(DEMO_PPTX)
    client.wait_for_completion(uid, poll_interval=0.1, max_wait=5.0)

    web_log = workspace_dirs["logs"] / "web_api" / "web_api.log"
    explainer_log = workspace_dirs["logs"] / "explainer" / "explainer.log"

    assert web_log.is_file()
    assert explainer_log.is_file()
    assert uid in web_log.read_text(encoding="utf-8")
    assert uid in explainer_log.read_text(encoding="utf-8")

    for logger_name in ("web_api", "werkzeug", "explainer"):
        rotating_handlers = [
            h for h in logging.getLogger(logger_name).handlers
            if isinstance(h, TimedRotatingFileHandler)
        ]
        assert any(h.backupCount == 5 for h in rotating_handlers)
