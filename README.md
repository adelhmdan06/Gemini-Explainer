# Gemini-Explainer (Stage 3 — SQLite + SQLAlchemy)

Multi-process system that accepts `.pptx` uploads over HTTP, tracks users and upload lifecycle metadata in a shared **SQLite** database via **SQLAlchemy 2.0**, processes presentations asynchronously with Gemini, and exposes an installable Python client package.

## Project Structure

- `db/` — Shared SQLAlchemy ORM models (`User`, `Upload`), engine/session helpers, and `init_db` CLI (`db/explainer.db`).
- `web_api/` — Flask HTTP server (`POST /upload`, `GET /status/<uid>`, `GET /status?email=...&filename=...`, `GET /history/<email>`) with email validation and rotating logs.
- `explainer/` — Continuous DB-driven background worker that processes pending uploads and records statuses, timestamps, and error messages.
- `client/` — Installable `gemini-explainer-client` Python package (`pyproject.toml`).
- `tests/` — `pytest` suite covering ORM constraints, cascades, properties, API endpoints, worker lifecycle, email validation, history, and multi-process end-to-end execution.
- `uploads/` / `outputs/` — Shared filesystem storage keyed strictly by `<uid>.pptx` and `<uid>.json`.
- `logs/` — Daily rotating logs with 5-day retention (`logs/web_api/web_api.log`, `logs/explainer/explainer.log`).

## Quick Start

1. Install dependencies (includes editable install of `client/`):
   ```bash
   pip install -r requirements.txt
   ```
2. Set your API key:
   ```bash
   export GEMINI_API_KEY="your-key-here"
   ```
3. Initialize the SQLite database (`db/explainer.db`):
   ```bash
   python -m db.init_db
   ```
   *(Pass `--reset` to drop and recreate all tables.)*
4. Start the Web API and Explainer in two separate terminals:
   ```bash
   python -m web_api
   ```
   ```bash
   python -m explainer --interval 10
   ```
   *(Run a single Explainer instance against the same SQLite database.)*

## Client Usage

```python
from gemini_explainer_client import ExplainerClient

client = ExplainerClient("http://127.0.0.1:5000")

# Upload with optional email (omit email for anonymous upload)
uid = client.upload("tests/demo.pptx", email="alice@gmail.com")

# Check status by UID or by (email, filename) for the latest upload
status = client.status(uid)
latest = client.status(email="alice@gmail.com", filename="demo.pptx")

# View upload history summary for a user
history = client.history("alice@gmail.com")
```

## API Endpoints

- `POST /upload` — multipart form with `file` (`.pptx`) and optional `email`. Rejects invalid/disposable emails with `400`. Returns `{"uid": "..."}`.
- `GET /status/<uid>` — returns JSON with `uid`, `status` (`pending`, `processing`, `done`, `failed`, or `not found`), `filename`, `upload_time`, `finish_time`, `email`, `error_message`, and parsed `explanation`. Returns `404` when not found.
- `GET /status?email=<email>&filename=<filename>` — returns the **latest** matching upload for that user and filename.
- `GET /history/<email>` — returns a JSON list of upload summary objects ordered newest-first (`404` if user unknown, `400` if invalid email).

## Testing

```bash
python -m pytest -v
```
