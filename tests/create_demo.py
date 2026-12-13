"""Generate a demo PowerPoint (.pptx) presentation for testing."""

from pathlib import Path
from pptx import Presentation


def create_demo_presentation(output_path: Path) -> None:
    """Create a 3-slide demo presentation (2 text slides + 1 blank slide)."""
    prs = Presentation()

    slide1 = prs.slides.add_slide(prs.slide_layouts[1])
    slide1.shapes.title.text = "  Introduction to Recursion   "
    slide1.placeholders[1].text = (
        "A function that calls itself.\x0b"
        "Base case and recursive case.\n\n\n"
        "Avoid   infinite\xa0loops!"
    )

    # Blank slide (should be skipped by parser)
    prs.slides.add_slide(prs.slide_layouts[6])

    slide3 = prs.slides.add_slide(prs.slide_layouts[1])
    slide3.shapes.title.text = "Big-O Notation"
    slide3.placeholders[1].text = (
        "Measures algorithm time and space complexity.\n"
        "Common classes: O(1), O(log n), O(n), O(n log n), O(n^2)."
    )

    output_path.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(output_path))
    print(f"Created demo presentation at {output_path}")


if __name__ == "__main__":
    create_demo_presentation(Path("tests/demo.pptx"))
