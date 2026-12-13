# Gemini-Explainer (Stage 1)

A modular Python CLI tool that extracts text from PowerPoint (.pptx) presentations, explains each non-empty slide concurrently using Google's Gemini AI (asyncio), and saves structured explanations to a .json file with the same base name.

## Project Structure
- main.py: CLI entry point using argparse
- explainer/parser.py: .pptx text/table extraction, whitespace sanitization, blank-slide skipping
- explainer/client.py: Async Gemini client (concurrency limit, timeout, 429 retry, per-slide error logging)
- explainer/service.py: Orchestration layer and JSON export
- tests/: Demo presentation (demo.pptx) and pytest system test

## Setup & Usage

    pip install -r requirements.txt
    export GEMINI_API_KEY="your-api-key"
    python main.py tests/demo.pptx --timeout 30 --concurrency 3
    pytest -v
