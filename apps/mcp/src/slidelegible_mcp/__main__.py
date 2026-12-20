"""Entry point: ``slidelegible-mcp --allow DIR`` or ``python -m slidelegible_mcp --allow DIR``."""

from __future__ import annotations

import logging
import sys

from .config import ConfigError, parse_args


def main(argv: list[str] | None = None) -> int:
    # stdout carries the MCP protocol; logs go to stderr only.
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(message)s")
    try:
        settings = parse_args(argv)
    except ConfigError as exc:
        print(f"slidelegible-mcp: {exc}", file=sys.stderr)
        return 2
    from .server import run

    run(settings)
    return 0


if __name__ == "__main__":
    sys.exit(main())
