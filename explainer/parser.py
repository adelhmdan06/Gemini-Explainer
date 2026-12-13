"""PowerPoint (.pptx) parsing and text sanitization utilities."""

from dataclasses import dataclass
from pathlib import Path
import re
from pptx import Presentation


@dataclass(frozen=True)
class SlideContent:
    """Extracted and sanitized text content of a single presentation slide."""

    slide_number: int
    title: str
    content: str


def sanitize_text(text: str) -> str:
    """Normalize whitespace and strip PowerPoint-specific control characters."""
    if not text:
        return ""

    cleaned = text.replace("\x0b", "\n").replace("\xa0", " ")
    cleaned = re.sub(r"[\x00-\x08\x0c-\x1f\x7f]", "", cleaned)
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in cleaned.splitlines()]
    cleaned = "\n".join(lines)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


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
            if shape == title_shape:
                continue

            if shape.has_text_frame:
                cleaned = sanitize_text(shape.text_frame.text)
                if cleaned:
                    body_parts.append(cleaned)

            if shape.has_table:
                for row in shape.table.rows:
                    row_cells = [sanitize_text(cell.text) for cell in row.cells]
                    row_text = " | ".join(cell for cell in row_cells if cell)
                    if row_text:
                        body_parts.append(row_text)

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
