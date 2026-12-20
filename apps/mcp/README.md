# SlideLegible MCP server

A local [MCP](https://modelcontextprotocol.io/) server that lets an AI client check and fix text contrast in `.pptx` files. It runs over **stdio** only (ADR 003) and calls the shared core for all analysis and correction.

## Run

From the repository root, after `uv sync`:

```sh
uv run slidelegible-mcp --allow /absolute/path/to/decks
```

The server only reads and writes files inside the `--allow` folders. It refuses to start without one.

| Option | Environment variable | Default |
| --- | --- | --- |
| `--allow DIR` (repeatable) | `SLIDELEGIBLE_MCP_ALLOW` (separated by `:` on Linux/macOS, `;` on Windows) | required |
| `--output-dir DIR` | `SLIDELEGIBLE_MCP_OUTPUT_DIR` | next to the source file |
| `--max-mb N` | `SLIDELEGIBLE_MCP_MAX_MB` | 100 |
| `--max-slides N` | `SLIDELEGIBLE_MCP_MAX_SLIDES` | 500 |

Renderer settings (`SLIDELEGIBLE_RENDERER` and others) are the same as for the web tool; see the main README.

### Client configuration

Most clients take a JSON entry like this (Claude Desktop: `claude_desktop_config.json`):

```json
{
  "mcpServers": {
    "slidelegible": {
      "command": "uv",
      "args": [
        "--directory", "/absolute/path/to/SlideLegible",
        "run", "slidelegible-mcp",
        "--allow", "/absolute/path/to/decks"
      ]
    }
  }
}
```

Claude Code:

```sh
claude mcp add slidelegible -- uv --directory /absolute/path/to/SlideLegible run slidelegible-mcp --allow /absolute/path/to/decks
```

## Tools

| Tool | What it does |
| --- | --- |
| `analyze_presentation` | Analyzes a `.pptx` with a policy (`comfortable`, `projector`, `strict_aaa`). Returns an `analysis_id`, a summary, the slides with issues, and up to 50 suggestions. Reports progress. Writes nothing. |
| `get_report` | Pages through findings (default: everything except `pass` and `decorative`), filtered by slide and status, with the suggestions that fix them. |
| `apply_corrections` | Applies all or selected suggestions and writes a **new** `.pptx` (and optionally an HTML report). Never overwrites a file. |
| `render_preview` | Returns one slide as a PNG image. Needs ONLYOFFICE or LibreOffice. |

Paths may be absolute or relative to the first allowed folder.

## Behavior

- **Source files are never changed.** Without `output_path`, the output is `<name>-slidelegible.pptx`, numbered (`-2`, `-3`…) when taken. An explicit `output_path` must not exist.
- **Stale plans are refused.** `apply_corrections` re-reads the source and fails with `stale_plan` if it changed after the analysis.
- **Same selection, same file.** Applying the same suggestions twice produces identical content in two files.
- **Memory only.** The server keeps the latest 8 analyses and the rendered pages of the latest 2 decks, and nothing else; it writes only the files you ask for.
- **One job at a time.** Tool calls that do work run one after another on a worker thread.

## Errors

Errors come back as tool errors (`isError: true`) with `structuredContent.error` = `{category, code, message}`, and the text `[code] message`.

| Category | Examples of `code` |
| --- | --- |
| `invalid_input` | `not_pptx`, `not_a_zip`, `unknown_policy`, `output_exists`, `nothing_applied`, `bad_slide` |
| `permission_denied` | `path_not_allowed` |
| `not_found` | `file_not_found`, `folder_not_found`, `unknown_analysis` |
| `resource_limit_exceeded` | `file_too_large`, `too_many_slides`, `package_too_large` |
| `correction_conflict` | `stale_plan` |
| `rendering_unavailable` / `rendering_failure` | `no_renderer`, `page_count_mismatch` |
| `internal` | `internal_error` (details only in the server log, on stderr) |

## Not included

Remote Streamable HTTP is not offered; it needs authentication, isolation and storage rules first (ADR 003). There are no MCP resources or prompts.
