# Gemini-Explainer (Stage 1)

A modular Python CLI tool that extracts text from PowerPoint (`.pptx`) presentations, explains each non-empty slide concurrently using the official Google GenAI SDK (`google-genai`) and `asyncio`, and exports structured explanations to a `.json` file alongside the input file.

## Project Structure

- `main.py` — CLI entry point built with `argparse`
- `explainer/__init__.py` — Public package exports
- `explainer/parser.py` — `.pptx` text and table extraction, whitespace/control-character sanitization, and blank-slide skipping
- `explainer/client.py` — Async `google-genai` client with semaphore concurrency limiting, per-request timeouts, exponential-backoff retries (`429`, `5xx`, timeouts), and per-slide error isolation
- `explainer/service.py` — Input validation, orchestration layer, and UTF-8 JSON export
- `tests/` — Sample presentation (`demo.pptx`) and `pytest` unit and system tests

## Setup

1. **Install dependencies:**
   ```bash
   pip install -r requirements.txt
   ```

2. **Get and configure your Gemini API key:**
   Create an API key in [Google AI Studio](https://aistudio.google.com/apikey) and set it as the `GEMINI_API_KEY` environment variable:

   - **Linux / macOS / Git Bash:**
     ```bash
     export GEMINI_API_KEY="your-api-key"
     ```
   - **Windows (PowerShell):**
     ```powershell
     $env:GEMINI_API_KEY="your-api-key"
     ```
   - **Windows (Persistent across terminals):**
     ```cmd
     setx GEMINI_API_KEY "your-api-key"
     ```

## Usage

Run the CLI on any `.pptx` presentation:

```bash
python main.py tests/demo.pptx --model gemini-3.5-flash-lite --timeout 30 --concurrency 3
```

| Flag | Default | Description |
| :--- | :--- | :--- |
| `pptx_path` | *(required)* | Path to the input `.pptx` file |
| `--model` | `gemini-3.5-flash-lite` | Gemini model name |
| `--timeout` | `30.0` | Per-slide request timeout in seconds |
| `--concurrency` | `3` | Maximum concurrent Gemini API requests |

### Output Format

Explanations are saved to `<presentation_name>.json` (for example, `tests/demo.json`):

```json
[
  {
    "slide_number": 1,
    "title": "Introduction",
    "status": "success",
    "explanation": "..."
  }
]
```

## Running Tests

```bash
pytest -v
```
