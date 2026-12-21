"""Operator settings for the local stdio server.

Every setting comes from the command line or an environment variable, never from
a tool call: the MCP client can only use the folders the operator allowed.
"""

from __future__ import annotations

import argparse
import os
from dataclasses import dataclass
from pathlib import Path

from slidelegible.pptx.package import DEFAULT_LIMITS, PackageLimits

ENV_ALLOW = "SLIDELEGIBLE_MCP_ALLOW"
ENV_OUTPUT_DIR = "SLIDELEGIBLE_MCP_OUTPUT_DIR"
ENV_MAX_MB = "SLIDELEGIBLE_MCP_MAX_MB"
ENV_MAX_SLIDES = "SLIDELEGIBLE_MCP_MAX_SLIDES"

DEFAULT_MAX_MB = 100
DEFAULT_MAX_SLIDES = 500
MAX_ANALYSES = 8  # analyses kept in memory; the oldest is dropped first
MAX_RENDERED_DECKS = 2  # decks whose rendered pages are kept for previews


class ConfigError(ValueError):
    """The operator configuration is unusable; the server does not start."""


@dataclass(frozen=True)
class Settings:
    roots: tuple[Path, ...]
    output_dir: Path | None = None
    max_bytes: int = DEFAULT_MAX_MB * 1024 * 1024
    max_slides: int = DEFAULT_MAX_SLIDES

    @property
    def limits(self) -> PackageLimits:
        return PackageLimits(
            max_parts=DEFAULT_LIMITS.max_parts,
            max_part_bytes=DEFAULT_LIMITS.max_part_bytes,
            max_total_bytes=DEFAULT_LIMITS.max_total_bytes,
            max_compression_ratio=DEFAULT_LIMITS.max_compression_ratio,
            max_slides=self.max_slides,
        )

    @classmethod
    def create(
        cls,
        roots: list[str],
        output_dir: str | None = None,
        max_mb: float = DEFAULT_MAX_MB,
        max_slides: int = DEFAULT_MAX_SLIDES,
    ) -> Settings:
        if not roots:
            raise ConfigError(
                f"No allowed folder. Pass --allow DIR (repeatable) or set {ENV_ALLOW}."
            )
        resolved = tuple(dict.fromkeys(_existing_dir(r, "--allow") for r in roots))
        out = _existing_dir(output_dir, "--output-dir") if output_dir else None
        if out is not None and out not in resolved:
            resolved = (*resolved, out)
        if max_mb <= 0 or max_slides <= 0:
            raise ConfigError("Limits must be positive.")
        return cls(resolved, out, int(max_mb * 1024 * 1024), max_slides)


def _existing_dir(raw: str, flag: str) -> Path:
    path = Path(raw).expanduser()
    if not path.is_absolute():
        raise ConfigError(f"{flag} needs an absolute path: {raw}")
    try:
        path = path.resolve(strict=True)
    except OSError as exc:
        raise ConfigError(f"{flag} folder does not exist: {raw}") from exc
    if not path.is_dir():
        raise ConfigError(f"{flag} is not a folder: {raw}")
    return path


def parse_args(argv: list[str] | None = None) -> Settings:
    parser = argparse.ArgumentParser(
        prog="slidelegible-mcp",
        description="SlideLegible MCP server (stdio). Checks and fixes text contrast in .pptx "
        "files inside the allowed folders.",
    )
    parser.add_argument(
        "--allow",
        action="append",
        default=[],
        metavar="DIR",
        help=f"folder the client may read and write (repeatable; also {ENV_ALLOW}, "
        f"separated by '{os.pathsep}')",
    )
    parser.add_argument(
        "--output-dir",
        default=os.environ.get(ENV_OUTPUT_DIR),
        metavar="DIR",
        help="where corrected files go by default (default: next to the source file)",
    )
    parser.add_argument(
        "--max-mb",
        type=float,
        default=float(os.environ.get(ENV_MAX_MB, DEFAULT_MAX_MB)),
        help=f"largest .pptx accepted, in MB (default {DEFAULT_MAX_MB})",
    )
    parser.add_argument(
        "--max-slides",
        type=int,
        default=int(os.environ.get(ENV_MAX_SLIDES, DEFAULT_MAX_SLIDES)),
        help=f"most slides accepted (default {DEFAULT_MAX_SLIDES})",
    )
    args = parser.parse_args(argv)
    roots = list(args.allow)
    env_roots = os.environ.get(ENV_ALLOW, "")
    roots += [r for r in env_roots.split(os.pathsep) if r.strip()]
    return Settings.create(roots, args.output_dir, args.max_mb, args.max_slides)
