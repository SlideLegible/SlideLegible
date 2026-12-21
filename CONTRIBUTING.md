# Contributing to SlideLegible

Thanks for helping. Open an issue first for anything larger than a small fix, so we can agree on the approach.

## Set up

```sh
uv sync
cd apps/web/frontend && npm ci && cd ../../..
```

LibreOffice is optional but needed for the renderer tests and previews (`sudo apt install libreoffice-impress fonts-noto-cjk` on Debian/Ubuntu).

## Where code goes

- **Domain logic lives in `packages/core`** (parsing, colors, contrast, corrections, writing, rendering, reports). The Web backend (`apps/web/backend`) and the MCP server (`apps/mcp`) only translate their protocol to core calls. If both adapters need something, it belongs in core.
- **Never change a file the user gave you.** Outputs are new files; the writer edits only the XML parts it must, and `pptx/validate.py` checks that before anything is returned.
- **Mark renderer-dependent behavior.** Results measured from a rendered page are estimates (`rendered_estimate`) and must say so.
- **The report shape is public.** Changing `AnalysisResult.report()` means updating `schemas/report-<version>.json` and bumping `REPORT_SCHEMA_VERSION`.

## Tests

| Command | What |
| --- | --- |
| `uv run pytest -m "not renderer"` | Everything that needs no office suite (what CI runs on Python 3.11–3.13) |
| `uv run pytest -m renderer` | Real LibreOffice: rendering, sampling, fixed decks re-rendered, visual baselines |
| `uv run ruff check . && uv run ruff format --check . && uv run mypy` | Lint, format, types |
| `cd apps/web/frontend && npm run build` | Frontend type check and build |

Add a fixture deck in `tests/fixtures/decks.py` for every PowerPoint construct you support or fix. Hostile inputs go in `packages/core/tests/test_security.py`; anything both adapters do goes in `tests/integration`.

Visual baselines are per LibreOffice version (`tests/renderer/baselines/libreoffice-<major.minor>/`). When a rendering change is intended, regenerate them with `uv run python tests/renderer/visual.py` on that version and look at the images before committing. CI runs Ubuntu's LibreOffice (26.2 today).

`uv run python tests/benchmarks/bench.py [deck.pptx ...]` measures time and memory per stage; run it before and after changes to parsing, rendering, or sampling.

## Pull requests

- One topic per pull request; describe what changed for the user and how you verified it.
- CI must pass. If you add a dependency, commit `uv.lock` and update `requirements.txt` and `docs/dependency-and-platform-support.md`.
- The project is licensed AGPL-3.0-or-later. By contributing you agree that your contribution is licensed the same way.
