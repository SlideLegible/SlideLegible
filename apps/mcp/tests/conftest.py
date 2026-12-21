from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import decks
import pymupdf
import pytest
from slidelegible.pptx.package import PptxPackage
from slidelegible.render import RendererInfo
from slidelegible_mcp.config import Settings
from slidelegible_mcp.tools import Workspace


@dataclass
class BlankRenderer:
    """Renders one white page per slide, so previews work without an office suite."""

    calls: int = 0
    info: RendererInfo = field(
        default_factory=lambda: RendererInfo("fake", True, None, None, "test")
    )

    def to_pdf(self, source: Path, work_dir: Path) -> Path:
        self.calls += 1
        slides = len(PptxPackage(source.read_bytes()).slide_parts)
        doc = pymupdf.open()
        for _ in range(slides):
            doc.new_page(width=960, height=540)
        target = work_dir / "out.pdf"
        doc.save(target)
        return target


@pytest.fixture()
def root(tmp_path: Path) -> Path:
    folder = tmp_path / "allowed"
    folder.mkdir()
    return folder


@pytest.fixture()
def demo(root: Path) -> Path:
    path = root / "demo.pptx"
    path.write_bytes(decks.demo_deck())
    return path


@pytest.fixture()
def settings(root: Path) -> Settings:
    return Settings.create([str(root)])


@pytest.fixture()
def renderer() -> BlankRenderer:
    return BlankRenderer()


@pytest.fixture()
def workspace(settings: Settings, renderer: BlankRenderer) -> Workspace:
    """Analysis runs without a renderer unless a test asks for one (render=True)."""
    return Workspace(settings, lambda: renderer)
