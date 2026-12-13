"""Asynchronous Gemini API client with timeouts, rate-limit retries, and error isolation."""

import asyncio
import logging
from typing import Any

import google.generativeai as genai
from google.api_core.exceptions import ResourceExhausted, ServiceUnavailable

from explainer.parser import SlideContent

logger = logging.getLogger(__name__)


def build_prompt(slide: SlideContent) -> str:
    """Construct a structured educational prompt for a single presentation slide."""
    sections: list[str] = []
    if slide.title:
        sections.append(f"Slide Title: {slide.title}")
    if slide.content:
        sections.append(f"Content:\n{slide.content}")

    slide_text = "\n\n".join(sections)
    return (
        "You are an experienced software engineering tutor. "
        "Please explain the following slide clearly and concisely as if teaching "
        "a beginner software developer. Break down key concepts and include a short "
        "practical example when helpful.\n\n"
        f'"{slide_text}"'
    )


def _error_record(slide: SlideContent, message: str) -> dict[str, Any]:
    """Build a consistent error payload for a slide without aborting the batch."""
    return {
        "slide_number": slide.slide_number,
        "title": slide.title,
        "explanation": None,
        "status": "error",
        "error": message,
    }


async def explain_slide(
    model: genai.GenerativeModel,
    slide: SlideContent,
    semaphore: asyncio.Semaphore,
    timeout: float = 30.0,
    max_retries: int = 3,
) -> dict[str, Any]:
    """Explain one slide asynchronously with timeout, backoff retry, and error logging."""
    prompt = build_prompt(slide)

    async with semaphore:
        for attempt in range(1, max_retries + 1):
            try:
                response = await asyncio.wait_for(
                    model.generate_content_async(prompt),
                    timeout=timeout,
                )
                explanation = (getattr(response, "text", "") or "").strip()
                logger.info("Slide %d explained successfully.", slide.slide_number)
                return {
                    "slide_number": slide.slide_number,
                    "title": slide.title,
                    "explanation": explanation,
                    "status": "success",
                }

            except (ResourceExhausted, ServiceUnavailable) as exc:
                backoff = 2 ** attempt
                logger.warning(
                    "Slide %d throttled/unavailable (attempt %d/%d): %s. Retrying in %ds...",
                    slide.slide_number,
                    attempt,
                    max_retries,
                    exc,
                    backoff,
                )
                if attempt == max_retries:
                    logger.error(
                        "Slide %d failed after %d retries.",
                        slide.slide_number,
                        max_retries,
                    )
                    return _error_record(slide, f"Rate limit / service error: {exc}")
                await asyncio.sleep(backoff)

            except asyncio.TimeoutError:
                logger.error(
                    "Slide %d timed out after %.1f seconds.",
                    slide.slide_number,
                    timeout,
                )
                return _error_record(slide, f"Request timed out after {timeout}s")

            except Exception as exc:
                logger.exception(
                    "Slide %d failed with unexpected error.", slide.slide_number
                )
                return _error_record(slide, str(exc))

    return _error_record(slide, "Unknown error")


async def explain_all_slides(
    slides: list[SlideContent],
    api_key: str,
    model_name: str = "gemini-3.5-flash-lite",
    timeout: float = 30.0,
    max_concurrency: int = 3,
) -> list[dict[str, Any]]:
    """Concurrently explain all slides while preserving original slide order."""
    if not slides:
        return []

    genai.configure(api_key=api_key)
    model = genai.GenerativeModel(model_name)
    semaphore = asyncio.Semaphore(max_concurrency)

    tasks = [
        explain_slide(
            model=model,
            slide=slide,
            semaphore=semaphore,
            timeout=timeout,
        )
        for slide in slides
    ]
    return list(await asyncio.gather(*tasks))
