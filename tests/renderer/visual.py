"""Small renderer-tagged baseline images for visual regression checks.

Baselines live in ``tests/renderer/baselines/<renderer>-<major.minor>/`` because every
LibreOffice release draws text a little differently. Update them on purpose with::

    uv run python tests/renderer/visual.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

import pymupdf
from slidelegible.render import LibreOfficeRenderer, PageImage, RendererInfo

BASELINES = Path(__file__).parent / "baselines"
SHRINK = 3  # 1/8 of 150 DPI: about 250 x 140 pixels per slide
# A pixel "differs" when any channel moves by more than this (0-255).
PIXEL_TOLERANCE = 48
# A slide fails when more than this share of pixels differ (anti-aliasing and font hinting
# move a few edge pixels between runs; a wrong color or a missing shape moves many).
MAX_DIFFERENT_SHARE = 0.02


def tag(info: RendererInfo) -> str | None:
    match = re.search(r"(\d+)\.(\d+)", info.version or "")
    return f"{info.name}-{match.group(1)}.{match.group(2)}" if match else None


def small(page: PageImage) -> pymupdf.Pixmap:
    pix = pymupdf.Pixmap(page.png)  # type: ignore[no-untyped-call]
    pix.shrink(SHRINK)  # type: ignore[no-untyped-call]
    return pix


def different_share(a: pymupdf.Pixmap, b: pymupdf.Pixmap) -> float:
    if (a.width, a.height, a.n) != (b.width, b.height, b.n):
        return 1.0
    sa, sb, n = a.samples, b.samples, a.n
    pixels = a.width * a.height
    differing = 0
    for i in range(0, len(sa), n):
        if any(abs(sa[i + c] - sb[i + c]) > PIXEL_TOLERANCE for c in range(n)):
            differing += 1
    return differing / pixels


def main() -> int:
    sys.path.insert(0, str(Path(__file__).parents[1] / "fixtures"))
    import decks
    from slidelegible.render import render_pptx

    renderer = LibreOfficeRenderer()
    name = tag(renderer.info) if renderer.info.available else None
    if name is None:
        print("LibreOffice not found", file=sys.stderr)
        return 1
    folder = BASELINES / name
    folder.mkdir(parents=True, exist_ok=True)
    for index, page in enumerate(render_pptx(renderer, decks.demo_deck()), start=1):
        small(page).save(str(folder / f"demo-{index}.png"))  # type: ignore[no-untyped-call]
    print(f"Wrote baselines to {folder} ({renderer.info.version})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
