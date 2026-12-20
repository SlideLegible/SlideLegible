"""The corrected package keeps everything it did not mean to change."""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Callable

import decks
import pytest
from pptx import Presentation
from slidelegible.api import analyze_presentation, apply_corrections
from slidelegible.errors import UnsafeModification
from slidelegible.policy import get_policy
from slidelegible.pptx.package import PptxPackage
from slidelegible.pptx.validate import validate_export
from slidelegible.pptx.writer import build_package

DECKS: list[Callable[[], bytes]] = [
    decks.deck_basic,
    decks.deck_dark_slide,
    decks.deck_theme_text,
    decks.deck_shape_style,
    decks.deck_layout_background,
    decks.deck_gradients,
    decks.deck_image,
    decks.deck_table,
    decks.deck_misc,
    decks.deck_group,
    decks.demo_deck,
]


@pytest.mark.parametrize("build", DECKS, ids=lambda f: f.__name__)
@pytest.mark.parametrize("soften", [False, True])
def test_every_fixture_exports_cleanly(build: Callable[[], bytes], soften: bool) -> None:
    data = build()
    result = analyze_presentation(data, "t.pptx", get_policy("comfortable", soften=soften))
    out = apply_corrections(result)  # validates internally; raises on any problem
    original, corrected = PptxPackage(data), PptxPackage(out.data)
    changed = {n for n in original.part_order if original.parts[n] != corrected.parts[n]}
    assert all(n.startswith("ppt/slide") for n in changed), changed
    assert bool(changed) == bool(out.applied)
    assert len(Presentation(io.BytesIO(out.data)).slides) == len(result.inspection.slides)


def _demo() -> tuple[PptxPackage, str]:
    pkg = PptxPackage(decks.demo_deck())
    return pkg, pkg.slide_parts[0]


def test_validation_accepts_an_identical_copy() -> None:
    pkg, slide = _demo()
    validate_export(pkg, build_package(pkg, {}), {slide})


def test_unexpected_change_is_refused() -> None:
    pkg, slide = _demo()
    out = build_package(pkg, {"ppt/presentation.xml": pkg.parts["ppt/presentation.xml"] + b" "})
    with pytest.raises(UnsafeModification, match="presentation.xml changed"):
        validate_export(pkg, out, {slide})


def test_missing_part_is_refused() -> None:
    pkg, slide = _demo()
    buf = io.BytesIO()
    victim = next(
        n for n in pkg.part_order if n.startswith("ppt/slideLayouts/") and n.endswith(".xml")
    )
    with zipfile.ZipFile(buf, "w") as z:
        for name in pkg.part_order:
            if name != victim:
                z.writestr(name, pkg.parts[name])
    with pytest.raises(UnsafeModification) as exc:
        validate_export(pkg, buf.getvalue(), {slide})
    assert "list of parts" in exc.value.message and "broken relationships" in exc.value.message


def test_duplicate_shape_id_is_refused() -> None:
    pkg, slide = _demo()
    xml = pkg.parts[slide]
    ids = [int(x) for x in re.findall(rb'<p:cNvPr id="(\d+)"', xml)]
    assert len(ids) >= 2
    dup = xml.replace(f'<p:cNvPr id="{ids[1]}"'.encode(), f'<p:cNvPr id="{ids[0]}"'.encode(), 1)
    with pytest.raises(UnsafeModification, match="duplicate shape ids"):
        validate_export(pkg, build_package(pkg, {slide: dup}), {slide})


def test_malformed_edited_part_is_refused() -> None:
    pkg, slide = _demo()
    with pytest.raises(UnsafeModification):
        validate_export(pkg, build_package(pkg, {slide: b"<p:sld"}), {slide})


def test_broken_new_relationship_is_refused() -> None:
    pkg, slide = _demo()
    rels = pkg.rels_part_for(slide)
    extra = (
        b'<Relationship Id="rIdX" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
        b'relationships/image" Target="../media/nowhere.png"/></Relationships>'
    )
    broken = pkg.parts[rels].replace(b"</Relationships>", extra)
    with pytest.raises(UnsafeModification, match="broken relationships"):
        validate_export(pkg, build_package(pkg, {rels: broken}), {slide, rels})
