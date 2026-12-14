# Gemini-Explainer (Stage 2)

A distributed Python system that accepts PowerPoint (`.pptx`) presentations over an HTTP Web API, explains slides asynchronously with Google's Gemini API (`google-genai`), and provides a standalone installable Python client package.

## Architecture

The system is split into three independent components with zero cross-component imports:

- **`web_api/`** — Flask HTTP server (`POST /upload`, `GET /status/<uid>`) that stores uploaded files and serves processing status.
- **`explainer/`** — Continuous background worker that polls `uploads/`, explains new presentations using the Stage 1 async Gemini pipeline, and writes JSON outputs to `outputs/`.
- **`client/`** — Standalone installable Python package (`gemini-explainer-client`) providing `ExplainerClient` and the `Status` dataclass.

Both `web_api` and `explainer` resolve `uploads/`, `outputs/`, and `logs/` relative to the repository root, so they share the exact same directories regardless of your working directory.

### Shared File Contract

- **Uploaded files (`uploads/`):** `{uid}__{YYYYMMDDTHHMMSSffffffZ}__{original_filename}`
- **Output files (`outputs/`):** `{uid}__{YYYYMMDDTHHMMSSffffffZ}__{original_stem}.json`
- **Daily rotating logs (`logs/`):** `logs/web_api/web_api.log` and `logs/explainer/explainer.log` (rotated daily at midnight, 5-day retention).

## Setup

1. **Install dependencies (including the editable client package):**
   ```bash
   pip install -r requirements.txt
   ```

2. **Configure your Gemini API key** from [Google AI Studio](https://aistudio.google.com/apikey):
   ```bash
   export GEMINI_API_KEY="your-api-key"
   ```

## Running the System (Stage 2)

Start the **Web API** and **Explainer Worker** in two separate terminals:

- **Terminal 1 — Web API:**
  ```bash
  python -m web_api
  ```
- **Terminal 2 — Explainer Worker:**
  ```bash
  python -m explainer --interval 10 --model gemini-3.5-flash-lite --timeout 30 --concurrency 3
  ```

### HTTP Endpoints

| Method & Path | Description | Responses |
| :--- | :--- | :--- |
| `POST /upload` | Upload a `.pptx` file (`multipart/form-data`, key `file`) | `200` `{"uid": "..."}` / `400` invalid file |
| `GET /status/<uid>` | Check upload status (`pending`, `done`, `not found`) | `200` status JSON / `404` when `not found` |

### Using the Python Client

Install in editable mode directly from `client/` if needed (`pip install --editable ./client`), then import from any directory:

```python
from gemini_explainer_client import ExplainerClient

client = ExplainerClient("[http://127.0.0.1:5000](http://127.0.0.1:5000)")
uid = client.upload("tests/demo.pptx")
status = client.wait_for_completion(uid)

if status.is_done():
    print(status.filename, status.timestamp)
    print(status.explanation)
```

## Stage 1 CLI Usage

The original standalone CLI remains fully functional:

```bash
python main.py tests/demo.pptx --model gemini-3.5-flash-lite --timeout 30 --concurrency 3
```

## Running Tests

```bash
pytest -v
```
