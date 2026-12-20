"""Time and memory of each stage, per deck.

    uv run python tests/benchmarks/bench.py                 # synthetic fixture decks
    uv run python tests/benchmarks/bench.py deck.pptx ...   # your own decks
    uv run python tests/benchmarks/bench.py --no-render     # skip LibreOffice/ONLYOFFICE

Each stage runs once on a fresh copy (the first render also starts the office suite,
so it is slower). Peak memory is Python allocations only (tracemalloc), not the renderer.
"""

from __future__ import annotations

import argparse
import sys
import time
import tracemalloc
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

sys.path.insert(0, str(Path(__file__).parents[1] / "fixtures"))

from slidelegible.api import analyze_presentation, apply_corrections  # noqa: E402
from slidelegible.policy import get_policy  # noqa: E402
from slidelegible.pptx.inspect import inspect_package  # noqa: E402
from slidelegible.pptx.package import PptxPackage  # noqa: E402
from slidelegible.render import get_renderer, release_renderers, render_pptx  # noqa: E402

T = TypeVar("T")


def measure(work: Callable[[], T]) -> tuple[T, float, float]:
    tracemalloc.start()
    start = time.perf_counter()
    try:
        result = work()
    finally:
        seconds = time.perf_counter() - start
        peak = tracemalloc.get_traced_memory()[1] / 1048576
        tracemalloc.stop()
    return result, seconds, peak


def decks_to_run(paths: list[str]) -> list[tuple[str, bytes]]:
    if paths:
        return [(Path(p).name, Path(p).read_bytes()) for p in paths]
    import decks

    big = decks._new()
    for i in range(60):
        slide = big.slides.add_slide(big.slide_layouts[decks.BLANK])
        for j in range(5):
            decks._textbox(slide, f"第 {i + 1} 張第 {j + 1} 行淺灰字", "AAAAAA", top=1 + j, size=20)
    return [
        ("demo (8 slides)", decks.demo_deck()),
        ("table", decks.deck_table()),
        ("60 slides x 5 runs", decks._save(big)),
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("decks", nargs="*")
    parser.add_argument("--no-render", action="store_true")
    args = parser.parse_args()
    renderer = None if args.no_render else get_renderer()
    policy = get_policy("comfortable")
    label = f"{renderer.info.name} {renderer.info.version or ''}" if renderer else "none"
    print(f"renderer: {label}")
    columns = [("deck", 24), ("MB", 6), ("slides", 7), ("parse", 8), ("analyze", 9)]
    columns += [("render", 8), ("full", 8), ("apply", 8), ("peak MB", 9)]
    header = "".join(f"{n:<{w}}" if n == "deck" else f"{n:>{w}}" for n, w in columns)
    print(header)
    print("-" * len(header))
    try:
        for name, data in decks_to_run(args.decks):
            pkg, t_parse, m1 = measure(lambda: inspect_package(PptxPackage(data), name))
            _, t_analyze, m2 = measure(lambda: analyze_presentation(data, name, policy))
            t_render = 0.0
            if renderer is not None:
                _, t_render, _ = measure(lambda: render_pptx(renderer, data))
            result, t_full, m3 = measure(lambda: analyze_presentation(data, name, policy, renderer))
            _, t_apply, m4 = measure(lambda: apply_corrections(result))
            print(
                f"{name[:23]:<24}{len(data) / 1048576:>6.1f}{len(pkg.slides):>7}"
                f"{t_parse:>8.2f}{t_analyze:>9.2f}{t_render:>8.2f}{t_full:>8.2f}{t_apply:>8.2f}"
                f"{max(m1, m2, m3, m4):>9.1f}"
            )
    finally:
        release_renderers()
    print("seconds; 'analyze' is without a renderer, 'full' is with it (renders twice when")
    print("pictures or gradients need sampling).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
