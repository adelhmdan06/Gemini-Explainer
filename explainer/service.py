"""High-level orchestration layer reusable across CLI and future stages."""

import json
import logging
import os
from pathlib import Path
from typing import Any

from explainer.client import explain_all_slides
from explainer.parser import extract_slides

logger = logging.getLogger(__name__)


async def explain_presentation(
    pptx_path: Path,
    api_key: str | None = None,
    model_name: str = "gemini-3.5-flash-lite",
    timeout: float = 30.0,
    max_concurrency: int = 3,
    save_json: bool = True,
) -> tuple[list[dict[str, Any]], Path | None]:
    """Parse a presentation, explain slides concurrently, and optionally save JSON."""
    pptx_path = Path(pptx_path)
    if not pptx_path.exists():
        raise FileNotFoundError(f"Presentation file not found: {pptx_path}")
    if pptx_path.suffix.lower() != ".pptx":
        raise ValueError(f"Expected a .pptx file, got: {pptx_path.name}")
    if timeout <= 0:
        raise ValueError("Timeout must be greater than 0.")
    if max_concurrency < 1:
        raise ValueError("Concurrency must be at least 1.")

    resolved_key = api_key or os.getenv("GEMINI_API_KEY")
    if not resolved_key:
        raise EnvironmentError(
            "GEMINI_API_KEY environment variable is not set. "
            "Export it before running the explainer."
        )

    logger.info("Parsing presentation: %s", pptx_path)
    slides = extract_slides(pptx_path)
    logger.info("Found %d non-empty slide(s).", len(slides))

    explanations = await explain_all_slides(
        slides=slides,
        api_key=resolved_key,
        model_name=model_name,
        timeout=timeout,
        max_concurrency=max_concurrency,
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
