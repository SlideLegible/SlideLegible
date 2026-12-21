"""End-to-end checks with a real LibreOffice. Run with ``pytest -m renderer``.

Skipped when LibreOffice is not installed. CI runs them in a separate job.
"""

from __future__ import annotations

from collections.abc import Iterator

import decks
import pymupdf
import pytest
import visual
from slidelegible.api import AnalysisResult, analyze_presentation, apply_corrections
from slidelegible.model import Certainty
from slidelegible.policy import get_policy
from slidelegible.render import LibreOfficeRenderer, PageImage, release_renderers, render_pptx

pytestmark = pytest.mark.renderer


@pytest.fixture(scope="module")
def renderer() -> Iterator[LibreOfficeRenderer]:
    found = LibreOfficeRenderer()
    if not found.info.available:
        pytest.skip("LibreOffice is not installed")
    yield found
    release_renderers()


@pytest.fixture(scope="module")
def pages(renderer: LibreOfficeRenderer) -> list[PageImage]:
    return render_pptx(renderer, decks.demo_deck())


@pytest.fixture(scope="module")
def analysis(renderer: LibreOfficeRenderer) -> AnalysisResult:
    return analyze_presentation(decks.demo_deck(), "demo.pptx", get_policy("comfortable"), renderer)


def test_one_page_per_slide(pages: list[PageImage]) -> None:
    assert len(pages) == 8
    for page in pages:
        assert abs(page.width / page.height - 16 / 9) < 0.01


def test_text_is_found_on_the_pages(analysis: AnalysisResult) -> None:
    runs = [r for r in analysis.inspection.runs if r.text.strip()]
    located = [r for r in runs if r.glyphs]
    assert len(located) >= 0.9 * len(runs), [r.excerpt for r in runs if not r.glyphs]


def test_picture_and_gradient_backgrounds_are_measured(analysis: AnalysisResult) -> None:
    assert analysis.original_pages.error is None
    assert analysis.summary()["unknown_background"] == 0  # without a renderer it is 1
    photo = next(r for r in analysis.inspection.runs if r.excerpt.startswith("照片背景"))
    assert photo.background.certainty == Certainty.RENDERED
    assert photo.background.samples


def test_fixed_deck_passes_when_rendered_again(
    analysis: AnalysisResult, renderer: LibreOfficeRenderer
) -> None:
    fixed = apply_corrections(analysis)
    again = analyze_presentation(fixed.data, "fixed.pptx", get_policy("comfortable"), renderer)
    unfixable = {u.run_id for u in analysis.plan.unfixed}
    still_failing = [
        f.run.excerpt
        for f in again.findings
        if f.status.value == "fail" and f.run.id not in unfixable
    ]
    assert still_failing == []


def test_pages_match_the_baselines(pages: list[PageImage], renderer: LibreOfficeRenderer) -> None:
    name = visual.tag(renderer.info)
    folder = visual.BASELINES / (name or "unknown")
    if not folder.is_dir():
        pytest.skip(f"no baselines for {name}; run: uv run python tests/renderer/visual.py")
    worst = []
    for index, page in enumerate(pages, start=1):
        baseline = pymupdf.Pixmap(str(folder / f"demo-{index}.png"))  # type: ignore[no-untyped-call]
        share = visual.different_share(visual.small(page), baseline)
        worst.append((round(share, 4), index))
    assert max(worst)[0] <= visual.MAX_DIFFERENT_SHARE, sorted(worst, reverse=True)[:3]
