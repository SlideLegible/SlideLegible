"""Backgrounds are measured where the characters are, not over the whole text box.

The fake renderer draws the text at given positions, so no office suite is needed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import decks
import pymupdf
from lxml import etree
from pptx.enum.shapes import MSO_SHAPE
from pptx.slide import Slide
from pptx.util import Inches
from slidelegible.analyze import Status
from slidelegible.api import AnalysisResult, analyze_presentation, apply_corrections
from slidelegible.model import Certainty
from slidelegible.policy import get_policy
from slidelegible.pptx.package import PptxPackage
from slidelegible.pptx.writer import align_unwrapped_text, hide_text
from slidelegible.render import RendererInfo

A = f"{{{decks.A_NS}}}"
NAVY = "1F3864"


@dataclass
class FakeRenderer:
    """One white page; rectangles and texts are given in inches on a 13.333 x 7.5 slide."""

    rects: list[tuple[float, float, float, float, str]]
    texts: list[tuple[float, float, str]]
    sources: list[bytes] = field(default_factory=list)
    info: RendererInfo = RendererInfo("libreoffice", True, None, None, "fake")

    def to_pdf(self, source: Path, work_dir: Path) -> Path:
        self.sources.append(source.read_bytes())
        doc = pymupdf.open()
        page = doc.new_page(width=960, height=540)
        for x, y, w, h, rgb in self.rects:
            color = tuple(int(rgb[i : i + 2], 16) / 255 for i in (0, 2, 4))
            box = pymupdf.Rect(x * 72, y * 72, (x + w) * 72, (y + h) * 72)
            page.draw_rect(box, color=None, fill=color)
        if len(self.sources) == 1:  # later conversions have hidden text
            for x, y, text in self.texts:
                page.insert_text((x * 72, y * 72), text, fontsize=24, color=(1, 0, 0))
        target = work_dir / "out.pdf"
        doc.save(target)
        return target


def _deck(build: object) -> bytes:
    prs = decks._new()
    build(prs.slides.add_slide(prs.slide_layouts[decks.BLANK]))  # type: ignore[operator]
    return decks._save(prs)


def _block(slide: Slide, x: float, y: float, w: float, h: float, text: str = "") -> None:
    shape = slide.shapes.add_shape(MSO_SHAPE.RECTANGLE, Inches(x), Inches(y), Inches(w), Inches(h))
    shape.fill.solid()
    shape.fill.fore_color.rgb = decks.RGBColor.from_string(NAVY)
    shape.text_frame.text = text
    for run in shape.text_frame.paragraphs[0].runs:
        run.font.color.rgb = decks.RGBColor(255, 255, 255)


def _analyze(data: bytes, renderer: FakeRenderer) -> AnalysisResult:
    return analyze_presentation(data, "t.pptx", get_policy("projector"), renderer)


def test_short_text_in_wide_box_uses_only_its_own_background() -> None:
    def build(slide: Slide) -> None:
        _block(slide, 0, 0, 4, 7.5)
        decks._textbox(slide, "Short", "FFFFFF", left=0.5, top=1, width=11)

    result = _analyze(_deck(build), FakeRenderer([(0, 0, 4, 7.5, NAVY)], [(0.6, 1.6, "Short")]))
    finding = result.findings[0]
    assert finding.status == Status.PASS
    assert finding.run.background.color is not None
    assert finding.run.background.color.hex == NAVY


def test_text_running_out_of_its_shape_fails() -> None:
    text = "White text that leaves the dark shape"
    data = _deck(lambda slide: _block(slide, 1, 1, 2, 1, text))
    result = _analyze(data, FakeRenderer([(1, 1, 2, 1, NAVY)], [(1.1, 1.6, text)]))
    finding = result.findings[0]
    assert finding.run.overflows
    assert finding.status == Status.FAIL
    assert finding.run.background.certainty == Certainty.RENDERED
    assert finding.run.background.editable is None


def test_overflow_onto_the_same_color_keeps_the_exact_background() -> None:
    text = "The shape grew with its text"
    data = _deck(lambda slide: _block(slide, 1, 1, 2, 1, text))
    result = _analyze(data, FakeRenderer([(0, 0, 13, 7, NAVY)], [(1.1, 1.6, text)]))
    background = result.findings[0].run.background
    assert background.certainty == Certainty.EXACT and background.editable is not None


def test_runs_with_one_color_in_a_shape_get_one_fix() -> None:
    def build(slide: Slide) -> None:
        decks._gradient_bg(slide, "FFFFFF", "C0C0C0")
        box = decks._textbox(slide, "left ", "AAAAAA", left=0.5, width=12)
        run = box.text_frame.paragraphs[0].add_run()  # type: ignore[attr-defined]
        run.text = "right"
        run.font.color.rgb = decks.RGBColor.from_string("AAAAAA")
        run.font.size = decks.Pt(28)

    page = FakeRenderer([(6, 0, 7.4, 7.5, "C0C0C0")], [(0.6, 1.6, "left"), (9, 1.6, "right")])
    result = _analyze(_deck(build), page)
    assert all(len(r.glyphs) == len(r.text.strip()) for r in result.inspection.runs)
    assert len(result.plan.suggestions) == 1
    assert len(result.plan.suggestions[0].run_ids) == 2


def test_repeated_text_is_matched_to_its_own_shape() -> None:
    def build(slide: Slide) -> None:
        decks._textbox(slide, "1", "FFFFFF", left=1, top=1, width=8)
        decks._textbox(slide, "1", "FFFFFF", left=7, top=1, width=3)
        decks._textbox(slide, "11", "FFFFFF", left=1, top=4, width=3)

    page = FakeRenderer([], [(1.1, 1.6, "1"), (7.1, 1.6, "1"), (1.1, 4.6, "11")])
    runs = _analyze(_deck(build), page).inspection.runs
    assert [round(r.glyphs[0].x / 914_400) for r in runs] == [1, 7, 1]
    assert [len(r.glyphs) for r in runs] == [1, 1, 2]


def test_scrim_covers_text_outside_its_box() -> None:
    text = "White text wider than its box"

    def build(slide: Slide) -> None:
        picture = decks.io.BytesIO(decks.noisy_png())
        slide.shapes.add_picture(picture, 0, 0, Inches(13.333), Inches(7.5))
        decks._textbox(slide, text, "FFFFFF", left=1, top=1, width=1, height=1)

    result = _analyze(_deck(build), FakeRenderer([], [(1.1, 1.6, text)]))
    run = result.inspection.runs[0]
    assert run.scrim_anchor is not None
    right = run.scrim_anchor.off_x + run.scrim_anchor.ext_cx
    assert right >= max(g.right for g in run.glyphs) > Inches(2)
    # The output is not rendered again, so the result stays an estimate.
    checks = apply_corrections(result).verification
    assert checks and {c["status"] for c in checks} == {"estimate"}


def test_hidden_text_is_transparent_and_keeps_its_content() -> None:
    package = PptxPackage(hide_text(PptxPackage(decks.deck_misc())))
    runs = [r for part in package.slide_parts for r in package.xml(part).iter(f"{A}r")]
    assert runs
    for run in runs:
        assert run.findtext(f"{A}t")
        assert run.find(f"{A}rPr/{A}hlinkClick") is None
        alpha = run.find(f"{A}rPr/{A}solidFill/{A}srgbClr/{A}alpha")
        assert alpha is not None and alpha.get("val") == "0"


def test_unwrapped_text_is_widened_on_the_side_it_grows_to() -> None:
    def build(slide: Slide) -> None:
        for align in ("l", "r", "ctr", None):
            box = decks._textbox(slide, "text", "000000")
            body = box.text_frame._txBody  # type: ignore[attr-defined]
            body.bodyPr.set("wrap", "none")
            if align:
                body.p_lst[0].get_or_add_pPr().set("algn", align)

    package = PptxPackage(align_unwrapped_text(PptxPackage(_deck(build))))
    bodies: list[etree._Element] = list(package.xml(package.slide_parts[0]).iter(f"{A}bodyPr"))
    assert all(b.get("wrap") == "square" for b in bodies)
    widened = [{name for name in ("lIns", "rIns") if int(b.get(name, "0")) < 0} for b in bodies]
    assert widened == [{"rIns"}, {"lIns"}, {"lIns", "rIns"}, {"rIns"}]
