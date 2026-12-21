"""Path checks: every file the server reads or writes must be inside an allowed folder."""

from __future__ import annotations

import os
from pathlib import Path

from slidelegible.errors import InvalidInput, ResourceLimitExceeded, SlideLegibleError

from .config import Settings


class PermissionDenied(SlideLegibleError):
    category = "permission_denied"


class NotFound(SlideLegibleError):
    category = "not_found"


def _inside(path: Path, roots: tuple[Path, ...]) -> bool:
    return any(path == root or path.is_relative_to(root) for root in roots)


def _absolute(raw: str, settings: Settings) -> Path:
    if not raw or "\x00" in raw:
        raise InvalidInput("invalid_path", "The path is empty or invalid.")
    path = Path(raw).expanduser()
    # Relative paths are read against the first allowed folder.
    return path if path.is_absolute() else settings.roots[0] / path


def resolve_input(raw: str, settings: Settings) -> Path:
    """Resolve an existing .pptx inside the allowed folders (symlinks are followed first)."""
    path = _absolute(raw, settings)
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        # Do not reveal whether files outside the allowed folders exist.
        if not _inside(path.resolve(strict=False), settings.roots):
            raise PermissionDenied("path_not_allowed", _outside_message(raw)) from exc
        raise NotFound("file_not_found", f"File not found: {raw}") from exc
    if not _inside(resolved, settings.roots):
        raise PermissionDenied("path_not_allowed", _outside_message(raw))
    if not resolved.is_file():
        raise InvalidInput("not_a_file", f"Not a file: {raw}")
    if resolved.suffix.lower() != ".pptx":
        raise InvalidInput("not_pptx", "Only .pptx files are supported (not .ppt or .potx).")
    return resolved


def read_input(path: Path, settings: Settings) -> bytes:
    size = path.stat().st_size
    if size > settings.max_bytes:
        raise ResourceLimitExceeded(
            "file_too_large",
            f"The file is {size / 1048576:.1f} MB; the limit is "
            f"{settings.max_bytes / 1048576:.0f} MB.",
        )
    return path.read_bytes()


def resolve_output(raw: str, settings: Settings, suffix: str, *, may_exist: bool = False) -> Path:
    """Resolve a new file path inside the allowed folders.

    The file must not exist yet unless ``may_exist`` (the caller then picks a free name).
    """
    path = _absolute(raw, settings)
    if path.suffix.lower() != suffix:
        raise InvalidInput("bad_output_name", f"The output file name must end in {suffix}.")
    try:
        parent = path.parent.resolve(strict=True)
    except OSError as exc:
        if not _inside(path.parent.resolve(strict=False), settings.roots):
            raise PermissionDenied("path_not_allowed", _outside_message(raw)) from exc
        raise NotFound("folder_not_found", f"Folder not found: {path.parent}") from exc
    target = parent / path.name
    if not _inside(target, settings.roots):
        raise PermissionDenied("path_not_allowed", _outside_message(raw))
    if not may_exist and os.path.lexists(target):
        raise InvalidInput("output_exists", f"Will not overwrite an existing file: {target}")
    return target


def default_output(source: Path, settings: Settings, tag: str, suffix: str) -> Path:
    folder = settings.output_dir or source.parent
    return folder / f"{source.stem}-{tag}{suffix}"


def write_new(path: Path, data: bytes) -> Path:
    """Create ``path`` without ever replacing a file; add -2, -3... when the name is taken."""
    candidate = path
    for n in range(2, 1000):
        try:
            with open(candidate, "xb") as handle:
                handle.write(data)
            return candidate
        except FileExistsError:
            candidate = path.with_name(f"{path.stem}-{n}{path.suffix}")
    raise InvalidInput("output_exists", f"Too many files named like {path.name}.")


def write_exact(path: Path, data: bytes) -> Path:
    """Create exactly ``path``; fail if it appeared since it was checked."""
    try:
        with open(path, "xb") as handle:
            handle.write(data)
    except FileExistsError as exc:
        raise InvalidInput("output_exists", f"Will not overwrite an existing file: {path}") from exc
    return path


def _outside_message(raw: str) -> str:
    return f"{raw} is outside the folders this server may use."
