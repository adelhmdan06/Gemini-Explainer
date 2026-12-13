"""Command-Line Interface (CLI) entry point for Gemini-Explainer."""

import argparse
import asyncio
import logging
import sys
from pathlib import Path

from explainer.service import explain_presentation

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    """Parse CLI arguments."""
    parser = argparse.ArgumentParser(
        description=(
            "Explain PowerPoint (.pptx) slides asynchronously using Google Gemini "
            "and save the results as a JSON file."
        )
    )
    parser.add_argument(
        "pptx_path",
        type=Path,
        help="Path to the input PowerPoint (.pptx) file.",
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
        help="Per-slide API request timeout in seconds (default: 30.0).",
    )
    parser.add_argument(
        "--concurrency",
        type=int,
        default=3,
        help="Maximum number of concurrent Gemini requests (default: 3).",
    )
    return parser.parse_args(argv)


def main() -> None:
    """Run the CLI."""
    args = parse_args()
    try:
        asyncio.run(
            explain_presentation(
                pptx_path=args.pptx_path,
                model_name=args.model,
                timeout=args.timeout,
                max_concurrency=args.concurrency,
                save_json=True,
            )
        )
    except Exception as exc:
        logger.error("Execution failed: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
