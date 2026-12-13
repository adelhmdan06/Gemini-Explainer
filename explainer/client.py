"""Asynchronous Google Gemini client for explaining presentation slides."""

import asyncio
import logging
from typing import Any

from google import genai
from google.genai import errors

from .parser import SlideContent

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def build_prompt(slide: SlideContent) -> str:
    """Build a prompt for explaining a single presentation slide."""
    title_part = f"Title: {slide.title}\n" if slide.title else ""
    content_part = f"Content:\n{slide.content}" if slide.content else ""
    return (
        "You are an expert educator and presentation assistant. "
        "Explain the following presentation slide clearly and concisely so a learner "
        "can quickly grasp its key concepts and takeaways.\n\n"
        f"Slide {slide.slide_number}\n"
        f"{title_part}"
        f"{content_part}"
    ).strip()


async def explain_slide(
    client: genai.Client,
    slide: SlideContent,
    semaphore: asyncio.Semaphore,
    model_name: str = "gemini-3.5-flash-lite",
    timeout: float = 30.0,
    max_retries: int = 3,
    base_delay: float = 1.0,
) -> dict[str, Any]:
    """Explain a single slide asynchronously with semaphore throttling and retries."""
    prompt = build_prompt(slide)
    total_attempts = max_retries + 1

    async with semaphore:
        for attempt in range(max_retries + 1):
            try:
                response = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=model_name,
                        contents=prompt,
                    ),
                    timeout=timeout,
                )
                explanation = (response.text or "").strip()
                if not explanation:
                    raise ValueError("Gemini returned an empty response.")

                return {
                    "slide_number": slide.slide_number,
                    "title": slide.title,
                    "status": "success",
                    "explanation": explanation,
                }

            except errors.APIError as exc:
                is_retryable = exc.code in RETRYABLE_STATUS_CODES
                if not is_retryable or attempt >= max_retries:
                    logger.error(
                        "Slide %d: failed after %d/%d attempt(s) (HTTP %s): %s",
                        slide.slide_number,
                        attempt + 1,
                        total_attempts,
                        exc.code,
                        exc,
                    )
                    return {
                        "slide_number": slide.slide_number,
                        "title": slide.title,
                        "status": "error",
                        "error": str(exc),
                    }

                delay = base_delay * (2**attempt)
                logger.warning(
                    "Slide %d: attempt %d/%d failed (HTTP %s). Retrying in %.1fs (retry %d/%d)...",
                    slide.slide_number,
                    attempt + 1,
                    total_attempts,
                    exc.code,
                    delay,
                    attempt + 1,
                    max_retries,
                )
                await asyncio.sleep(delay)

            except (asyncio.TimeoutError, OSError, ValueError) as exc:
                if attempt >= max_retries:
                    logger.error(
                        "Slide %d: failed after %d/%d attempt(s): %s",
                        slide.slide_number,
                        attempt + 1,
                        total_attempts,
                        exc,
                    )
                    return {
                        "slide_number": slide.slide_number,
                        "title": slide.title,
                        "status": "error",
                        "error": str(exc),
                    }

                delay = base_delay * (2**attempt)
                logger.warning(
                    "Slide %d: attempt %d/%d failed (%s). Retrying in %.1fs (retry %d/%d)...",
                    slide.slide_number,
                    attempt + 1,
                    total_attempts,
                    exc,
                    delay,
                    attempt + 1,
                    max_retries,
                )
                await asyncio.sleep(delay)

    return {
        "slide_number": slide.slide_number,
        "title": slide.title,
        "status": "error",
        "error": "Exhausted retry attempts.",
    }


async def explain_all_slides(
    slides: list[SlideContent],
    api_key: str,
    model_name: str = "gemini-3.5-flash-lite",
    timeout: float = 30.0,
    max_concurrency: int = 3,
    max_retries: int = 3,
) -> list[dict[str, Any]]:
    """Explain all extracted slides concurrently while preserving slide order."""
    if not slides:
        return []

    client = genai.Client(api_key=api_key)
    semaphore = asyncio.Semaphore(max_concurrency)

    tasks = [
        explain_slide(
            client=client,
            slide=slide,
            semaphore=semaphore,
            model_name=model_name,
            timeout=timeout,
            max_retries=max_retries,
        )
        for slide in slides
    ]
    return await asyncio.gather(*tasks)