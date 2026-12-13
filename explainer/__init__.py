"""Gemini-Explainer core package."""

from explainer.parser import SlideContent, extract_slides, sanitize_text
from explainer.client import build_prompt, explain_all_slides, explain_slide
from explainer.service import explain_presentation

__all__ = [
    "SlideContent",
    "extract_slides",
    "sanitize_text",
    "build_prompt",
    "explain_slide",
    "explain_all_slides",
    "explain_presentation",
]
