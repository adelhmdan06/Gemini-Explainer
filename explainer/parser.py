from dataclasses import dataclass
from pathlib import Path
import re

from pptx import Presentation


@dataclass
class SlideContent:
    slide_number: int
    title: str
    content: str


def sanitize_text(text: str) -> str:
    """Normalize whitespace and strip control characters from extracted text."""
    text = text.replace("\xa0", " ")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.replace("\x0b", "\n").replace("\x0c", "\n")
    text = re.sub(r"[\x00-\x08\x0e-\x1f\x7f]", "", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r" *\n *", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _extract_shape_parts(shape, title_shape) -> list[str]:
    """Recursively extract sanitized text from text frames, tables, and groups."""
    if shape == title_shape:
        return []

    parts: list[str] = []

    if shape.has_text_frame:
        cleaned = sanitize_text(shape.text_frame.text)
        if cleaned:
            parts.append(cleaned)
    elif shape.has_table:
        for row in shape.table.rows:
            cells = [sanitize_text(cell.text) for cell in row.cells]
            row_text = " | ".join(cell for cell in cells if cell)
            if row_text:
                parts.append(row_text)
    elif hasattr(shape, "shapes"):
        for sub_shape in shape.shapes:
            parts.extend(_extract_shape_parts(sub_shape, title_shape))

    return parts


def extract_slides(pptx_path: Path) -> list[SlideContent]:
    """Extract and sanitize text from every non-empty slide in a .pptx file."""
    presentation = Presentation(str(pptx_path))
    slides_data: list[SlideContent] = []

    for index, slide in enumerate(presentation.slides, start=1):
        title_shape = slide.shapes.title
        title_text = (
            sanitize_text(title_shape.text)
            if title_shape is not None and title_shape.has_text_frame
            else ""
        )

        body_parts: list[str] = []
        for shape in slide.shapes:
            body_parts.extend(_extract_shape_parts(shape, title_shape))

        if slide.has_notes_slide and slide.notes_slide.notes_text_frame is not None:
            notes_text = sanitize_text(slide.notes_slide.notes_text_frame.text)
            if notes_text:
                body_parts.append(notes_text)

        body_text = "\n".join(body_parts).strip()

        if not title_text and not body_text:
            continue

        slides_data.append(
            SlideContent(
                slide_number=index,
                title=title_text,
                content=body_text,
            )
        )

    return slides_data
