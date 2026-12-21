"""Estimate backgrounds behind text from a rendered, text-free copy of the deck."""

from __future__ import annotations

import unicodedata
from collections import defaultdict
from dataclasses import replace

from .color import RGB, contrast_ratio, relative_luminance
from .model import BackgroundKind, Certainty, Inspection, Rect, TextRun
from .render import PageImage

PERCENTILES = (2, 10, 25, 50, 75, 90, 98)
UNIFORM_RATIO = 1.1  # p2 vs p98 contrast below this counts as a flat color
MAX_SAMPLES = 6_000
GLYPH_PADDING = 0.15  # of the character height; allows for small renderer differences
# A grown scrim reaches this far past the sampled area, so anti-aliased pixels on its
# edge are never part of the sample (0.05 in).
SCRIM_MARGIN_EMU = 45_720


def map_pages(inspection: Inspection, page_count: int) -> dict[int, int]:
    """Map slide index -> page index, accounting for hidden slides being skipped."""
    if page_count == len(inspection.slides):
        return {s.index: i for i, s in enumerate(inspection.slides)}
    visible = [s for s in inspection.slides if not s.hidden]
    if page_count == len(visible):
        return {s.index: i for i, s in enumerate(visible)}
    return {}


def _normalize(text: str) -> str:
    return "".join(unicodedata.normalize("NFKC", text).casefold().split())


def locate_text(inspection: Inspection, pages: list[PageImage]) -> None:
    """Find each run's characters on its rendered page and store their boxes.

    Runs that cannot be found (missing glyph mapping, updated fields, ...) keep an
    empty list and fall back to the whole text box.
    """
    mapping = map_pages(inspection, len(pages))
    by_slide: dict[int, list[TextRun]] = defaultdict(list)
    for run in inspection.runs:
        by_slide[run.slide_index].append(run)
    for slide, runs in by_slide.items():
        if slide in mapping:
            _locate_on_page(runs, pages[mapping[slide]], inspection)


def _locate_on_page(runs: list[TextRun], page: PageImage, inspection: Inspection) -> None:
    width, height = inspection.slide_width, inspection.slide_height
    stream: list[str] = []
    boxes: list[Rect] = []
    for g in page.glyphs:
        box = Rect(g.x0 * width, g.y0 * height, (g.x1 - g.x0) * width, (g.y1 - g.y0) * height)
        for char in _normalize(g.char):
            stream.append(char)
            boxes.append(box)
    haystack = "".join(stream)
    used = [False] * len(boxes)

    def find(text: str, run: TextRun) -> int | None:
        best: tuple[int, float, int] | None = None
        home = run.box or run.text_area
        start = haystack.find(text) if text else -1
        while start >= 0:
            span = range(start, start + len(text))
            if not any(used[i] for i in span):
                found = [boxes[i] for i in span]
                if run.box is None or any(run.box.intersects(b) for b in found):
                    # Short texts occur often: prefer the match that lies in the run's shape.
                    outside = sum(home is not None and not home.has_center_of(b) for b in found)
                    # Equally good matches are taken in drawing order.
                    distance = _distance(found, run.text_area) if outside else 0.0
                    candidate = (outside, distance, start)
                    if best is None or candidate < best:
                        best = candidate
            start = haystack.find(text, start + 1)
        return best[2] if best is not None else None

    def claim(text: str, run: TextRun, start: int) -> None:
        span = range(start, start + len(text))
        run.glyphs = [boxes[i] for i in span]
        for i in span:
            used[i] = True

    # Whole paragraphs are far less ambiguous than single runs; long ones go first.
    paragraphs: dict[tuple[object, ...], list[TextRun]] = defaultdict(list)
    for run in runs:
        paragraphs[(run.shape_path, run.cell, run.paragraph)].append(run)
    texts = [("".join(_normalize(r.text) for r in group), group) for group in paragraphs.values()]
    missing: list[TextRun] = []
    for text, group in sorted(texts, key=lambda item: -len(item[0])):
        start = find(text, group[0])
        if start is None:
            missing.extend(group)
            continue
        for run in group:
            part = _normalize(run.text)
            claim(part, run, start)
            start += len(part)
    for run in sorted(missing, key=lambda r: -len(r.text)):
        text = _normalize(run.text)
        start = find(text, run)
        if start is not None:
            claim(text, run, start)


def _distance(found: list[Rect], area: Rect | None) -> float:
    if area is None:
        return 0.0
    cx = (min(b.x for b in found) + max(b.right for b in found)) / 2
    cy = (min(b.y for b in found) + max(b.bottom for b in found)) / 2
    return abs(cx - (area.x + area.w / 2)) + abs(cy - (area.y + area.h / 2))


def sample_region(page: PageImage, areas: list[Rect], slide_w: int, slide_h: int) -> list[RGB]:
    """Colors at fixed luminance percentiles over all ``areas`` together."""
    regions: list[tuple[int, int, int, int]] = []
    for area in areas:
        x0 = max(0, int(area.x / slide_w * page.width))
        y0 = max(0, int(area.y / slide_h * page.height))
        x1 = min(page.width, int(area.right / slide_w * page.width + 0.5))
        y1 = min(page.height, int(area.bottom / slide_h * page.height + 0.5))
        if x1 > x0 and y1 > y0:
            regions.append((x0, y0, x1, y1))
    if not regions:
        return []
    count = sum((x1 - x0) * (y1 - y0) for x0, y0, x1, y1 in regions)
    step = max(1, int((count / MAX_SAMPLES) ** 0.5))
    pixels: list[tuple[float, RGB]] = []
    for x0, y0, x1, y1 in regions:
        for y in range(y0, y1, step):
            for x in range(x0, x1, step):
                r, g, b = page.pixel(x, y)
                color = RGB.from_255(r, g, b)
                pixels.append((relative_luminance(color), color))
    pixels.sort(key=lambda item: item[0])
    n = len(pixels)
    return [pixels[min(n - 1, int(p / 100 * (n - 1) + 0.5))][1] for p in PERCENTILES]


def apply_samples(
    inspection: Inspection, pages: list[PageImage], *, keep_layout: bool = True
) -> int:
    """Replace unresolved backgrounds with rendered estimates. Returns the count updated.

    The area behind the rendered characters is sampled when it is known, otherwise the
    whole text box. ``keep_layout`` is False when the text was removed instead of hidden:
    table rows may then have moved, so characters in tables are not used.
    """
    mapping = map_pages(inspection, len(pages))
    if not mapping:
        inspection.warnings.append(
            f"rendered page count ({len(pages)}) does not match slide count; sampling skipped"
        )
        return 0
    # Runs of one shape that share a color are measured together so they get the same fix.
    groups: dict[tuple[object, ...], list[TextRun]] = defaultdict(list)
    for run in inspection.runs:
        if run.background.needs_render or run.overflows:
            key = (run.slide_index, run.shape_path, run.cell, run.color, run.background.kind)
            groups[key].append(run)
    updated = 0
    for runs in groups.values():
        page_index = mapping.get(runs[0].slide_index)
        if page_index is None:
            continue
        areas: list[Rect] = []
        for run in runs:
            if run.glyphs and (keep_layout or run.cell is None):
                areas.extend(g.widened(g.h * GLYPH_PADDING) for g in run.glyphs)
            elif run.text_area is not None and run.text_area not in areas:
                areas.append(run.text_area)
        samples = sample_region(
            pages[page_index], areas, inspection.slide_width, inspection.slide_height
        )
        if not samples:
            continue
        for run in runs:
            if _update_background(run, samples):
                updated += 1
    _cover_overflow(inspection)
    return updated


def _update_background(run: TextRun, samples: list[RGB]) -> bool:
    bg = run.background
    if not bg.needs_render and bg.color is not None:
        # Overflowing text whose surroundings look like its own background: keep the
        # value from the file, which is exact and editable.
        if all(contrast_ratio(s, bg.color) < UNIFORM_RATIO for s in samples):
            return False
        kind = BackgroundKind.COMPLEX
        note: str | None = "text runs outside its shape"
    else:
        kind, note = bg.kind, bg.note
    uniform = contrast_ratio(samples[0], samples[-1]) < UNIFORM_RATIO
    if uniform and kind in (BackgroundKind.COMPLEX, BackgroundKind.UNKNOWN):
        kind = BackgroundKind.SOLID
    elif not uniform and kind == BackgroundKind.UNKNOWN:
        kind = BackgroundKind.COMPLEX
    # Background objects are shared between runs, so assign a new one.
    run.background = replace(
        bg,
        kind=kind,
        certainty=Certainty.RENDERED,
        color=samples[len(samples) // 2] if uniform else None,
        samples=[] if uniform else samples,
        layers=[*bg.layers, "rendered sample of the area behind the text"],
        editable=None,
        needs_render=False,
        note=note,
    )
    return True


def _cover_overflow(inspection: Inspection) -> None:
    """Grow scrim rectangles so they cover every glyph box that is sampled.

    Glyph boxes include the font's ascent, so even text that stays inside its shape can
    reach a little above it; a scrim that stopped at the shape would leave that strip
    uncovered and the text would still measure as failing.
    """
    shapes: dict[tuple[int, str], list[TextRun]] = defaultdict(list)
    for run in inspection.runs:
        shapes[(run.slide_index, run.shape_path)].append(run)
    for runs in shapes.values():
        box, anchor = runs[0].box, runs[0].scrim_anchor
        if box is None or anchor is None or box.w <= 0 or box.h <= 0:
            continue
        m = SCRIM_MARGIN_EMU
        sampled = [
            replace(g.widened(g.h * GLYPH_PADDING + m), y=g.y - m, h=g.h + 2 * m)
            for r in runs
            for g in r.glyphs
        ]
        if not sampled:
            continue
        rects = [box, *sampled]
        x0, y0 = min(r.x for r in rects), min(r.y for r in rects)
        x1, y1 = max(r.right for r in rects), max(r.bottom for r in rects)
        if (x0, y0, x1, y1) == (box.x, box.y, box.right, box.bottom):
            continue
        # The anchor uses the coordinates of the shape's group, the boxes those of the slide.
        sx, sy = anchor.ext_cx / box.w, anchor.ext_cy / box.h
        grown = replace(
            anchor,
            off_x=round(anchor.off_x + (x0 - box.x) * sx),
            off_y=round(anchor.off_y + (y0 - box.y) * sy),
            ext_cx=round((x1 - x0) * sx),
            ext_cy=round((y1 - y0) * sy),
        )
        for run in runs:
            run.scrim_anchor = grown
