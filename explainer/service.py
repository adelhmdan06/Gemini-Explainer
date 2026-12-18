"""Service layer connecting PowerPoint parsing and Gemini explanations."""

import json
import logging
import os
from pathlib import Path
from typing import Any

from .client import explain_all_slides
from .parser import extract_slides

logger = logging.getLogger(__name__)


class MissingApiKeyError(RuntimeError):
    """Raised when GEMINI_API_KEY is missing and slides require explanation."""


async def explain_presentation(
    pptx_path: Path,
    api_key: str | None = None,
    model_name: str = "gemini-3.5-flash-lite",
    timeout: float = 30.0,
    max_concurrency: int = 3,
    max_retries: int = 3,
    save_json: bool = True,
) -> tuple[list[dict[str, Any]], Path | None]:
    """Parse a presentation, explain slides concurrently, and optionally save JSON."""
    pptx_path = Path(pptx_path)

    if not pptx_path.is_file():
        raise FileNotFoundError(f"Presentation file not found: {pptx_path}")

    if pptx_path.suffix.lower() != ".pptx":
        raise ValueError(f"Expected a .pptx file, got: {pptx_path.name}")

    if timeout <= 0:
        raise ValueError("Timeout must be greater than 0.")

    if max_concurrency < 1:
        raise ValueError("Concurrency must be at least 1.")

    if max_retries < 0:
        raise ValueError("Maximum retries cannot be negative.")

    logger.info("Parsing presentation: %s", pptx_path)
    slides = extract_slides(pptx_path)
    logger.info("Found %d non-empty slide(s).", len(slides))

    explanations: list[dict[str, Any]] = []

    if slides:
        resolved_key = (api_key or os.getenv("GEMINI_API_KEY") or "").strip()

        if not resolved_key:
            raise MissingApiKeyError(
                "GEMINI_API_KEY environment variable is not set. "
                "Set it before running the explainer."
            )

        explanations = await explain_all_slides(
            slides=slides,
            api_key=resolved_key,
            model_name=model_name,
            timeout=timeout,
            max_concurrency=max_concurrency,
            max_retries=max_retries,
        )

    output_path: Path | None = None

    if save_json:
        output_path = pptx_path.with_suffix(".json")
        output_path.write_text(
            json.dumps(explanations, indent=2, ensure_ascii=False),
            encoding="utf-8",
        )
        logger.info("Saved explanations to: %s", output_path)

    return explanations, output_path
