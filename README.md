# SlideLegible

[![CI](https://github.com/SlideLegible/SlideLegible/actions/workflows/ci.yml/badge.svg)](https://github.com/SlideLegible/SlideLegible/actions/workflows/ci.yml)

SlideLegible is an open-source tool for finding and correcting text contrast problems in PowerPoint presentations while preserving the author's visual design.

PowerPoint color is often inherited through themes, layouts, placeholders, transparency, and layered artwork. That makes contrast problems difficult to spot consistently by eye or by inspecting a single color value. SlideLegible resolves those presentation details, explains its findings, and offers corrections you review before applying.

## Capabilities

- Inspect `.pptx` text, effective colors, and the background behind each piece of text.
- Evaluate text contrast with WCAG 2.x ratios, with APCA as supplementary information.
- Recommend minimally disruptive color changes and report the before-and-after values.
- Review slide previews and selectively apply recommendations.
- Export a corrected presentation and an HTML report in Traditional Chinese or English.

The scope is color contrast for [supported PowerPoint content](docs/supported-content.md). Picture and gradient backgrounds need a renderer; text that cannot be fixed safely is flagged instead of changed. Font sizing, line spacing, PDF correction, color-vision simulation, and PowerPoint add-ins are future possibilities.

## Interfaces and architecture

The project is a monorepo with a shared Python library at its center. The web backend and the MCP server both call the core APIs for parsing, analysis, correction, previews, and reports. Each adapter translates its own protocol inputs and outputs without reimplementing domain logic. A future CLI can use the same package.

```text
Web UI ── Web API ──┐
                    ├── SlideLegible Python core ── PPTX / rendering adapters
MCP client ─ MCP ───┘
```

The stack is Python, `python-pptx` with targeted `lxml` OOXML support, PyMuPDF, FastAPI, React/TypeScript with Vite, and the official Python MCP SDK. ONLYOFFICE (`x2t`) or LibreOffice headless renders previews. `uv`, pytest, Ruff, and mypy handle the workspace and checks, and GitHub Actions runs them on every pull request. Docker is not set up yet. Details and tradeoffs are in the [architecture](docs/architecture.md) and [decision records](docs/decisions/README.md).

## Project status

**The color contrast MVP works as a local web tool.** Upload a `.pptx`, choose a mode (comfortable reading, projector, strict AAA), review findings with original and corrected previews, accept or reject each change, and download the corrected deck and an HTML report. See [supported content](docs/supported-content.md) for exactly what is analyzed and changed. Font size and line spacing are not implemented.

The same checks are available to AI clients through a local [MCP server](apps/mcp/README.md) (stdio): `uv run slidelegible-mcp --allow /path/to/decks`.

Both refuse oversized or hostile files, check every corrected file before returning it, and keep data only briefly ([data retention and limits](docs/data-retention.md)). The web tool has **no login**: run it on your own machine only. Not done yet: remote MCP (Streamable HTTP) and a shared, authenticated deployment. Remaining work is tracked in the [implementation checklist](docs/TODO.md).

## Run locally

Requirements: [uv](https://docs.astral.sh/uv/) (Python 3.12 is installed by uv), Node.js 20.19+ or 22.12+, and optionally ONLYOFFICE Desktop Editors or LibreOffice for previews and photo/gradient backgrounds.

```sh
uv sync
cd apps/web/frontend
npm ci
npm run build
cd ../../..
uv run uvicorn slidelegible_web.app:app
```

Open <http://127.0.0.1:8000>. Uploaded files and generated images live in a private temporary folder; only the latest 10 uploads are kept and everything is deleted when the server stops. Limits and their environment variables are in [data retention and limits](docs/data-retention.md).

For frontend development, run the API with `uv run uvicorn slidelegible_web.app:app --reload` and, in `apps/web/frontend`, `npm run dev`; open the Vite URL (it forwards `/api` to port 8000).

### Docker

The image contains LibreOffice 26.2 and CJK fonts, so previews look the same on every machine:

```sh
docker build -t slidelegible .
docker run --rm -p 127.0.0.1:8000:8000 slidelegible
```

Keep `127.0.0.1:` in the port mapping; the tool has no login.

### Renderers

Rendering is optional. Without a renderer, solid backgrounds are still analyzed exactly, but picture and gradient backgrounds cannot be measured and there are no previews.

- **ONLYOFFICE Desktop Editors**: found automatically at `C:\Program Files\ONLYOFFICE\DesktopEditors\converter\x2t.exe` with its font cache in `%LOCALAPPDATA%\ONLYOFFICE\DesktopEditors\data\fonts` (open the app once so the cache exists).
- **LibreOffice**: found on `PATH` or in its default install folder.

Check what was found and run a test conversion:

```sh
uv run python -m slidelegible.render
uv run python -m slidelegible.render path/to/deck.pptx
```

Environment variables: `SLIDELEGIBLE_RENDERER` (`auto`, `onlyoffice`, `libreoffice`, `none`), `SLIDELEGIBLE_X2T`, `SLIDELEGIBLE_ONLYOFFICE_FONTS`, `SLIDELEGIBLE_SOFFICE`, `SLIDELEGIBLE_RENDER_TIMEOUT` (seconds).

### Checks and sample decks

```sh
uv run ruff check .
uv run mypy
uv run pytest                       # includes real-LibreOffice tests when it is installed
uv run pytest -m renderer           # only those
uv run python tests/benchmarks/bench.py
uv run python tests/fixtures/decks.py fixtures-out
```

CI runs Ruff (lint and format), mypy, and the tests that need no office suite on Python 3.11–3.13, builds the frontend, and runs the renderer tests in a separate job with Ubuntu's LibreOffice.

The last command writes synthetic test decks, including `demo.pptx` with every supported case; `examples/demo-low-contrast.pptx` is a copy.

## Documentation

- [Architecture](docs/architecture.md)
- [Repository structure](docs/repository-structure.md)
- [Core library specification](docs/core-library.md)
- [Supported content and known limitations](docs/supported-content.md)
- [Data retention, limits, and network exposure](docs/data-retention.md)
- [Algorithm design](docs/algorithm-design.md)
- [PowerPoint processing](docs/pptx-processing.md)
- [Web architecture](docs/web-architecture.md)
- [MCP architecture](docs/mcp-architecture.md)
- [Testing strategy](docs/testing-strategy.md)
- [Development plan](docs/development-plan.md)
- [Implementation checklist](docs/TODO.md)
- [Dependency and platform support](docs/dependency-and-platform-support.md)
- [Decision records](docs/decisions/README.md)

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). In short: keep domain behavior in the shared core, add regression fixtures for supported PowerPoint constructs, label renderer-dependent behavior, and make sure CI passes.

## License

SlideLegible is licensed under the [GNU Affero General Public License v3.0 or later](LICENSE) (AGPL-3.0-or-later), because it depends on PyMuPDF. See [ADR 004](docs/decisions/004-renderers-and-rasterizing.md).
