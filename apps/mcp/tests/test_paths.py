"""Only files inside the allowed folders can be read or written."""

from __future__ import annotations

import os
from pathlib import Path

import pytest
from slidelegible.errors import InvalidInput, ResourceLimitExceeded
from slidelegible_mcp.config import ConfigError, Settings, parse_args
from slidelegible_mcp.paths import (
    NotFound,
    PermissionDenied,
    read_input,
    resolve_input,
    resolve_output,
    write_new,
)


def test_settings_need_an_allowed_folder(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SLIDELEGIBLE_MCP_ALLOW", raising=False)
    with pytest.raises(ConfigError):
        parse_args([])
    with pytest.raises(ConfigError):
        Settings.create(["relative/folder"])
    with pytest.raises(ConfigError):
        Settings.create(["/does/not/exist/anywhere"])


def test_settings_from_env_and_output_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    a, b, out = tmp_path / "a", tmp_path / "b", tmp_path / "out"
    for d in (a, b, out):
        d.mkdir()
    monkeypatch.setenv("SLIDELEGIBLE_MCP_ALLOW", f"{a}{os.pathsep}{b}")
    settings = parse_args(["--output-dir", str(out), "--max-slides", "10"])
    assert settings.roots == (a.resolve(), b.resolve(), out.resolve())
    assert settings.output_dir == out.resolve()
    assert settings.limits.max_slides == 10


def test_inside_paths_resolve(settings: Settings, demo: Path) -> None:
    assert resolve_input(str(demo), settings) == demo.resolve()
    assert resolve_input("demo.pptx", settings) == demo.resolve()  # relative to first folder


def test_outside_paths_are_denied(settings: Settings, demo: Path, tmp_path: Path) -> None:
    outside = tmp_path / "secret.pptx"
    outside.write_bytes(demo.read_bytes())
    for raw in (str(outside), "../secret.pptx", str(demo.parent / ".." / "secret.pptx")):
        with pytest.raises(PermissionDenied):
            resolve_input(raw, settings)
    # A missing file outside is denied too, without saying whether it exists.
    with pytest.raises(PermissionDenied):
        resolve_input(str(tmp_path / "missing.pptx"), settings)
    with pytest.raises(NotFound):
        resolve_input("missing.pptx", settings)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need extra rights on Windows")
def test_symlink_escaping_the_folder_is_denied(
    settings: Settings, root: Path, tmp_path: Path, demo: Path
) -> None:
    outside = tmp_path / "secret.pptx"
    outside.write_bytes(demo.read_bytes())
    (root / "link.pptx").symlink_to(outside)
    (root / "linkdir").symlink_to(tmp_path)
    with pytest.raises(PermissionDenied):
        resolve_input("link.pptx", settings)
    with pytest.raises(PermissionDenied):
        resolve_output(str(root / "linkdir" / "out.pptx"), settings, ".pptx")
    (root / "inside.pptx").symlink_to(demo)
    assert resolve_input("inside.pptx", settings) == demo.resolve()


def test_only_pptx_files(settings: Settings, root: Path) -> None:
    (root / "old.ppt").write_bytes(b"x")
    with pytest.raises(InvalidInput) as exc:
        resolve_input("old.ppt", settings)
    assert exc.value.code == "not_pptx"
    with pytest.raises(InvalidInput):
        resolve_input(str(root), settings)


def test_size_limit(root: Path, demo: Path) -> None:
    settings = Settings.create([str(root)], max_mb=0.001)
    with pytest.raises(ResourceLimitExceeded):
        read_input(demo, settings)


def test_outputs_never_overwrite(settings: Settings, root: Path, demo: Path) -> None:
    with pytest.raises(InvalidInput) as exc:
        resolve_output(str(demo), settings, ".pptx")
    assert exc.value.code == "output_exists"
    with pytest.raises(InvalidInput):
        resolve_output(str(root / "out.html"), settings, ".pptx")
    with pytest.raises(NotFound):
        resolve_output(str(root / "nope" / "out.pptx"), settings, ".pptx")
    first = write_new(root / "x.pptx", b"1")
    second = write_new(root / "x.pptx", b"2")
    assert (first.name, second.name) == ("x.pptx", "x-2.pptx")
    assert first.read_bytes() == b"1"
