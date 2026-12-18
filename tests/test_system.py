"""Unit and end-to-end system tests for Stage 1 of Gemini-Explainer."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from explainer.parser import extract_slides, sanitize_text


def test_sanitize_text_normalizes_whitespace_and_control_chars():
    raw = "  Hello\xa0World\x0bLine   2\n\n\n\nLine 3  "
    assert sanitize_text(raw) == "Hello World\nLine 2\n\nLine 3"


def test_extract_slides_skips_blank_slides():
    demo_pptx = Path("tests/demo.pptx")
    assert demo_pptx.exists(), "Demo file tests/demo.pptx is missing."

    slides = extract_slides(demo_pptx)
    assert len(slides) == 2
    assert slides[0].slide_number == 1
    assert slides[0].title == "Introduction to Recursion"
    assert "Avoid infinite loops!" in slides[0].content
    assert slides[1].slide_number == 3
    assert slides[1].title == "Big-O Notation"


@pytest.mark.skipif(not os.getenv("GEMINI_API_KEY"), reason="GEMINI_API_KEY is not set")
def test_explainer_system_end_to_end():
    """System test: runs main.py with tests/demo.pptx and verifies tests/demo.json."""
    if not os.getenv("GEMINI_API_KEY"):
        pytest.fail("Set GEMINI_API_KEY environment variable before running system tests.")

    demo_pptx = Path("tests/demo.pptx")
    expected_json = Path("tests/demo.json")

    assert demo_pptx.exists(), "Demo presentation tests/demo.pptx is missing."

    if expected_json.exists():
        expected_json.unlink()

    result = subprocess.run(
        [sys.executable, "main.py", str(demo_pptx), "--timeout", "30"],
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, (
        f"CLI failed (exit {result.returncode}):\n"
        f"STDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
    )
    assert expected_json.exists(), "Expected output JSON file tests/demo.json was not created."

    data = json.loads(expected_json.read_text(encoding="utf-8"))
    assert isinstance(data, list)
    assert len(data) == 2
    assert data[0]["slide_number"] == 1
    assert data[1]["slide_number"] == 3
    assert all(
        item.get("status") == "success"
        and isinstance(item.get("explanation"), str)
        and item["explanation"].strip()
        for item in data
    )
