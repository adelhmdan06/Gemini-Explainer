"""Stage 3 test suite: SQLAlchemy ORM, Web API, DB-driven Explainer, Client, and Bonuses."""

from datetime import timedelta
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid

import pytest
import requests
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from werkzeug.serving import make_server

from db import (
    Upload,
    UploadStatus,
    User,
    create_db_engine,
    create_session_factory,
    init_db,
    utc_now,
)
from explainer.worker import ExplainerWorker
from gemini_explainer_client import ExplainerClient, Status, UploadSummary
from web_api.app import create_app

DEMO_PPTX = Path(__file__).resolve().parent / "demo.pptx"


def _get_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


@pytest.fixture()
def workspace_dirs(tmp_path: Path) -> dict[str, Path]:
    dirs = {
        "uploads": tmp_path / "uploads",
        "outputs": tmp_path / "outputs",
        "logs": tmp_path / "logs",
        "db": tmp_path / "db" / "test_explainer.db",
    }
    dirs["uploads"].mkdir(parents=True)
    dirs["outputs"].mkdir(parents=True)
    dirs["logs"].mkdir(parents=True)
    dirs["db"].parent.mkdir(parents=True)
    return dirs


@pytest.fixture()
def api_server(workspace_dirs: dict[str, Path]):
    app = create_app(
        uploads_dir=workspace_dirs["uploads"],
        outputs_dir=workspace_dirs["outputs"],
        logs_dir=workspace_dirs["logs"],
        db_path=workspace_dirs["db"],
        check_email_deliverability=False,
    )
    port = _get_free_port()
    server = make_server("127.0.0.1", port, app, threaded=True)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5.0)
        app.config["DB_ENGINE"].dispose()


def _make_worker(workspace_dirs: dict[str, Path], explain_fn=None) -> ExplainerWorker:
    return ExplainerWorker(
        uploads_dir=workspace_dirs["uploads"],
        outputs_dir=workspace_dirs["outputs"],
        logs_dir=workspace_dirs["logs"],
        db_path=workspace_dirs["db"],
        poll_interval=0.1,
        explain_fn=explain_fn,
    )


def test_orm_constraints_properties_and_cascade_delete(
    workspace_dirs: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify unique/check constraints, @property helpers, and cascading user deletes."""
    monkeypatch.setenv("GEMINI_EXPLAINER_UPLOADS_DIR", str(workspace_dirs["uploads"]))
    monkeypatch.setenv("GEMINI_EXPLAINER_OUTPUTS_DIR", str(workspace_dirs["outputs"]))

    eng = create_db_engine(workspace_dirs["db"])
    init_db(eng, drop_existing=True)
    Session = create_session_factory(eng)
    try:
        # 1. Unique email constraint
        with Session() as s:
            s.add(User(email="alice@example.com"))
            s.commit()
        with Session() as s:
            s.add(User(email="alice@example.com"))
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

        # 2. Check constraint on status
        with Session() as s:
            s.add(Upload(filename="bad.pptx", status="bogus_status"))
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

        # 2b. Check constraints on finish_time vs status and upload_time
        now = utc_now()
        invalid_rows = [
            Upload(filename="done_no_ts.pptx", status=UploadStatus.DONE, finish_time=None),
            Upload(filename="fail_no_ts.pptx", status=UploadStatus.FAILED, finish_time=None),
            Upload(filename="pend_with_ts.pptx", status=UploadStatus.PENDING, finish_time=now),
            Upload(
                filename="backwards.pptx",
                status=UploadStatus.DONE,
                upload_time=now,
                finish_time=now - timedelta(seconds=5),
            ),
        ]
        for bad_row in invalid_rows:
            with Session() as s:
                s.add(bad_row)
                with pytest.raises(IntegrityError):
                    s.commit()
                s.rollback()

        # 3. Properties + unique UID constraint
        with Session() as s:
            alice = s.scalar(select(User).where(User.email == "alice@example.com"))
            assert alice is not None
            user_upload = Upload(filename="deck.pptx", user=alice)
            anon_upload = Upload(filename="anon.pptx")
            s.add_all([user_upload, anon_upload])
            s.commit()

            assert user_upload.upload_path == workspace_dirs["uploads"].resolve() / f"{user_upload.uid}.pptx"
            assert user_upload.output_path == workspace_dirs["outputs"].resolve() / f"{user_upload.uid}.json"
            assert user_upload.get_upload_path(workspace_dirs["uploads"]) == user_upload.upload_path
            assert user_upload.get_output_path(workspace_dirs["outputs"]) == user_upload.output_path
            assert user_upload.is_done is False
            assert user_upload.is_failed is False
            assert user_upload.is_terminal is False
            assert user_upload.processing_duration is None

            user_upload.status = UploadStatus.DONE
            user_upload.finish_time = utc_now()
            s.commit()
            assert user_upload.is_done is True
            assert user_upload.is_terminal is True
            assert user_upload.processing_duration is not None

            dup_uid = user_upload.uid
            s.add(Upload(uid=dup_uid, filename="dup.pptx"))
            with pytest.raises(IntegrityError):
                s.commit()
            s.rollback()

        # 4. Cascade delete removes user uploads, preserves anonymous upload
        with Session() as s:
            alice = s.scalar(select(User).where(User.email == "alice@example.com"))
            assert alice is not None
            s.delete(alice)
            s.commit()

        with Session() as s:
            remaining = s.scalars(select(Upload)).all()
            assert len(remaining) == 1
            assert remaining[0].filename == "anon.pptx"
            assert remaining[0].user_id is None
    finally:
        eng.dispose()


def test_anonymous_upload_uses_uid_only_filename_and_stores_db_row(
    api_server: str,
    workspace_dirs: dict[str, Path],
) -> None:
    client = ExplainerClient(base_url=api_server)
    uid = client.upload(DEMO_PPTX)

    parsed_uid = uuid.UUID(uid)
    saved_files = list(workspace_dirs["uploads"].iterdir())
    assert len(saved_files) == 1
    assert saved_files[0].name == f"{parsed_uid}.pptx"

    status = client.status(uid)
    assert isinstance(status, Status)
    assert status.uid == str(parsed_uid)
    assert status.status == UploadStatus.PENDING
    assert status.filename == "demo.pptx"
    assert status.email is None
    assert status.upload_time is not None
    assert status.finish_time is None
    assert status.explanation is None
    assert status.is_pending() is True
    assert status.is_done() is False


def test_email_upload_normalizes_and_reuses_user(
    api_server: str,
    workspace_dirs: dict[str, Path],
) -> None:
    client = ExplainerClient(base_url=api_server)
    uid1 = client.upload(DEMO_PPTX, email="Alice@Example.com")
    uid2 = client.upload(DEMO_PPTX, email="alice@example.com")
    assert uid1 != uid2

    eng = create_db_engine(workspace_dirs["db"])
    Session = create_session_factory(eng)
    try:
        with Session() as s:
            users = s.scalars(select(User)).all()
            uploads = s.scalars(select(Upload)).all()
            assert len(users) == 1
            assert users[0].email == "alice@example.com"
            assert len(uploads) == 2
            assert {u.user_id for u in uploads} == {users[0].id}
    finally:
        eng.dispose()


def test_upload_rejects_invalid_and_disposable_emails(
    api_server: str,
    workspace_dirs: dict[str, Path],
) -> None:
    client = ExplainerClient(base_url=api_server)

    for bad_email in ("", "   ", "not-an-email", "temp@mailinator.com", "user@yopmail.com"):
        with pytest.raises(requests.HTTPError) as exc_info:
            client.upload(DEMO_PPTX, email=bad_email)
        assert exc_info.value.response.status_code == 400

    assert list(workspace_dirs["uploads"].iterdir()) == []

    # Verify DNS deliverability rejection when enabled
    strict_app = create_app(
        uploads_dir=workspace_dirs["uploads"],
        outputs_dir=workspace_dirs["outputs"],
        logs_dir=workspace_dirs["logs"],
        db_path=workspace_dirs["db"],
        check_email_deliverability=True,
    )
    try:
        with strict_app.test_client() as test_client:
            with DEMO_PPTX.open("rb") as fh:
                resp = test_client.post(
                    "/upload",
                    data={
                        "file": (fh, "demo.pptx"),
                        "email": "user@this-domain-does-not-exist-987654.invalid",
                    },
                    content_type="multipart/form-data",
                )
        assert resp.status_code == 400
    finally:
        strict_app.config["DB_ENGINE"].dispose()


def test_explainer_transitions_processing_to_done_and_skips_reprocessing(
    api_server: str,
    workspace_dirs: dict[str, Path],
) -> None:
    seen_calls: list[Path] = []
    observed_midflight_statuses: list[str] = []

    async def fake_explain(pptx_path: Path, **_kwargs):
        seen_calls.append(pptx_path)
        eng = create_db_engine(workspace_dirs["db"])
        Session = create_session_factory(eng)
        try:
            with Session() as s:
                row = s.scalar(select(Upload))
                assert row is not None
                observed_midflight_statuses.append(row.status)
        finally:
            eng.dispose()
        return [{"slide_number": 1, "title": "Intro", "status": "success"}], None

    client = ExplainerClient(base_url=api_server)
    uid = client.upload(DEMO_PPTX, email="dev@example.com")

    worker = _make_worker(workspace_dirs, explain_fn=fake_explain)
    try:
        first_run = worker.run_once()
        second_run = worker.run_once()
    finally:
        worker.close()

    assert len(first_run) == 1
    assert first_run[0].name == f"{uid}.json"
    assert second_run == []
    assert len(seen_calls) == 1
    assert observed_midflight_statuses == [UploadStatus.PROCESSING]

    status = client.status(uid)
    assert status.is_done() is True
    assert status.is_terminal() is True
    assert status.finish_time is not None
    assert status.email == "dev@example.com"
    assert status.explanation == [
        {"slide_number": 1, "title": "Intro", "status": "success"}
    ]


def test_status_by_email_and_filename_returns_latest_upload(
    api_server: str,
    workspace_dirs: dict[str, Path],
) -> None:
    async def fake_explain(**_kwargs):
        return [{"slide_number": 1, "status": "success"}], None

    client = ExplainerClient(base_url=api_server)
    first_uid = client.upload(DEMO_PPTX, email="bob@example.com")

    worker = _make_worker(workspace_dirs, explain_fn=fake_explain)
    try:
        worker.run_once()
    finally:
        worker.close()

    time.sleep(0.02)
    second_uid = client.upload(DEMO_PPTX, email="bob@example.com")

    latest = client.status(email="bob@example.com", filename="demo.pptx")
    assert latest.uid == second_uid
    assert latest.is_pending() is True

    earlier = client.status(first_uid)
    assert earlier.uid == first_uid
    assert earlier.is_done() is True


def test_status_errors_and_client_validation(api_server: str) -> None:
    client = ExplainerClient(base_url=api_server)

    for missing in (str(uuid.uuid4()), "not-a-uuid"):
        with pytest.raises(requests.HTTPError) as exc_info:
            client.status(missing)
        assert exc_info.value.response.status_code == 404

    resp = requests.get(f"{api_server}/status", params={"email": "a@example.com"}, timeout=5.0)
    assert resp.status_code == 400

    with pytest.raises(ValueError):
        client.status()
    with pytest.raises(ValueError):
        client.status(str(uuid.uuid4()), email="a@example.com", filename="demo.pptx")


def test_failed_upload_records_error_and_does_not_block_next_upload(
    api_server: str,
    workspace_dirs: dict[str, Path],
) -> None:
    call_count = {"n": 0}

    async def flaky_explain(**_kwargs):
        call_count["n"] += 1
        if call_count["n"] == 1:
            raise RuntimeError("Corrupt slide XML payload")
        return [{"slide_number": 1, "status": "success"}], None

    client = ExplainerClient(base_url=api_server)
    uid_fail = client.upload(DEMO_PPTX, email="ops@example.com")
    uid_ok = client.upload(DEMO_PPTX, email="ops@example.com")

    worker = _make_worker(workspace_dirs, explain_fn=flaky_explain)
    try:
        outputs = worker.run_once()
    finally:
        worker.close()

    assert len(outputs) == 1
    assert outputs[0].name == f"{uid_ok}.json"

    failed_status = client.status(uid_fail)
    assert failed_status.is_failed() is True
    assert failed_status.is_terminal() is True
    assert failed_status.finish_time is not None
    assert failed_status.error_message is not None
    assert "Corrupt slide XML payload" in failed_status.error_message
    assert not (workspace_dirs["outputs"] / f"{uid_fail}.json").exists()

    ok_status = client.status(uid_ok)
    assert ok_status.is_done() is True


def test_missing_api_key_keeps_upload_pending_with_error_message(
    api_server: str,
    workspace_dirs: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    client = ExplainerClient(base_url=api_server)
    uid = client.upload(DEMO_PPTX)

    worker = _make_worker(workspace_dirs)
    try:
        outputs = worker.run_once()
    finally:
        worker.close()

    assert outputs == []
    assert list(workspace_dirs["outputs"].iterdir()) == []

    status = client.status(uid)
    assert status.is_pending() is True
    assert status.finish_time is None
    assert status.error_message is not None
    assert "GEMINI_API_KEY" in status.error_message


def test_history_endpoint_and_client_method(
    api_server: str,
    workspace_dirs: dict[str, Path],
) -> None:
    async def fake_explain(**_kwargs):
        return [{"slide_number": 1, "status": "success"}], None

    client = ExplainerClient(base_url=api_server)
    uid1 = client.upload(DEMO_PPTX, email="carol@example.com")
    worker = _make_worker(workspace_dirs, explain_fn=fake_explain)
    try:
        worker.run_once()
    finally:
        worker.close()

    time.sleep(0.02)
    uid2 = client.upload(DEMO_PPTX, email="carol@example.com")
    client.upload(DEMO_PPTX, email="dave@example.com")

    summaries = client.history("Carol@Example.com")
    assert len(summaries) == 2
    assert all(isinstance(s, UploadSummary) for s in summaries)
    assert summaries[0].uid == uid2
    assert summaries[0].status == UploadStatus.PENDING
    assert summaries[1].uid == uid1
    assert summaries[1].is_done() is True
    assert summaries[1].processing_duration is not None

    with pytest.raises(requests.HTTPError) as exc_404:
        client.history("nobody@example.com")
    assert exc_404.value.response.status_code == 404

    with pytest.raises(requests.HTTPError) as exc_400:
        client.history("not-an-email")
    assert exc_400.value.response.status_code == 400


def test_subprocess_independent_processes(tmp_path: Path) -> None:
    """Launch web_api and explainer as independent OS processes sharing SQLite + folders."""
    uploads = tmp_path / "uploads"
    outputs = tmp_path / "outputs"
    logs = tmp_path / "logs"
    db_file = tmp_path / "db" / "explainer.db"
    uploads.mkdir()
    outputs.mkdir()
    logs.mkdir()
    db_file.parent.mkdir()

    port = _get_free_port()
    base_url = f"http://127.0.0.1:{port}"
    repo_root = Path(__file__).resolve().parent.parent

    env = os.environ.copy()
    env["HOST"] = "127.0.0.1"
    env["PORT"] = str(port)
    env["GEMINI_EXPLAINER_DB_PATH"] = str(db_file)
    env["GEMINI_EXPLAINER_UPLOADS_DIR"] = str(uploads)
    env["GEMINI_EXPLAINER_OUTPUTS_DIR"] = str(outputs)
    env["GEMINI_EXPLAINER_LOGS_DIR"] = str(logs)
    env["GEMINI_EXPLAINER_CHECK_DELIVERABILITY"] = "false"

    web_proc = subprocess.Popen(
        [sys.executable, "-m", "web_api"],
        cwd=str(repo_root),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    worker_proc = subprocess.Popen(
        [sys.executable, "-m", "explainer", "--interval", "0.2"],
        cwd=str(repo_root),
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )

    try:
        client = ExplainerClient(base_url=base_url, timeout=15.0)
        deadline = time.monotonic() + 10.0
        while time.monotonic() < deadline:
            try:
                requests.get(
                    f"{base_url}/status/{uuid.uuid4()}",
                    timeout=1.0,
                )
                break
            except requests.RequestException:
                time.sleep(0.1)

        uid = client.upload(DEMO_PPTX, email="e2e@example.com")
        assert (uploads / f"{uid}.pptx").is_file()

        history_items = client.history("e2e@example.com")
        assert len(history_items) == 1 and history_items[0].uid == uid

        if os.getenv("GEMINI_API_KEY"):
            finished = client.wait_for_completion(uid, poll_interval=0.5, max_wait=45.0)
            assert finished.is_done() is True
            assert (outputs / f"{uid}.json").is_file()
            assert isinstance(finished.explanation, list) and len(finished.explanation) >= 1
        else:
            # Verify real worker picks up the row and keeps it pending with a clear error
            deadline = time.monotonic() + 5.0
            current = client.status(uid)
            while time.monotonic() < deadline and not current.error_message:
                time.sleep(0.2)
                current = client.status(uid)
            assert current.is_pending() is True
            assert current.error_message and "GEMINI_API_KEY" in current.error_message

        assert (logs / "web_api" / "web_api.log").is_file()
        assert (logs / "explainer" / "explainer.log").is_file()
    finally:
        for proc in (web_proc, worker_proc):
            proc.terminate()
            try:
                proc.wait(timeout=5.0)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(tmp_path, ignore_errors=True)


def test_atomic_claim_and_startup_sweep(
    api_server: str,
    workspace_dirs: dict[str, Path],
) -> None:
    async def fake_explain(**_kwargs):
        return [{"slide_number": 1, "status": "success"}], None

    client = ExplainerClient(base_url=api_server)
    uid = uuid.UUID(client.upload(DEMO_PPTX, email="sweep@example.com"))

    eng = create_db_engine(workspace_dirs["db"])
    Session = create_session_factory(eng)
    worker = _make_worker(workspace_dirs, explain_fn=fake_explain)
    try:
        with Session() as s:
            row = s.scalar(select(Upload).where(Upload.uid == uid))
            assert row is not None
            row.status = UploadStatus.PROCESSING
            row.finish_time = None
            s.commit()

        # Already-claimed row must not be double-processed
        assert worker.process_upload(uid) is None

        # Startup sweep resets stuck 'processing' row back to 'pending'
        assert worker.reset_stale_processing_uploads() == 1
        assert worker.reset_stale_processing_uploads() == 0

        status_after_sweep = client.status(str(uid))
        assert status_after_sweep.is_pending() is True
        assert status_after_sweep.finish_time is None

        outputs = worker.run_once()
        assert len(outputs) == 1
        assert outputs[0].name == f"{uid}.json"
        assert client.status(str(uid)).is_done() is True
    finally:
        worker.close()
        eng.dispose()
