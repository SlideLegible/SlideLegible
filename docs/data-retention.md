# Data Retention, Limits, and Network Exposure

SlideLegible runs on your own machine. Presentations are never sent anywhere else, and slide text and file contents are not logged.

## Web tool

| What | Where | How long |
| --- | --- | --- |
| Uploaded `.pptx` | A private temporary folder created at start-up | Until it is one of more than the latest 10 uploads, or the server stops |
| Analyses, corrected files, previews | Same folder and in memory | Deleted together with their upload |
| Jobs | Memory | Deleted together with their upload |

Uploads that still have a queued or running job are kept until the job ends. Download what you need before it is dropped; an expired link returns 404.

| Limit | Default | Environment variable |
| --- | --- | --- |
| File size | 100 MB | `SLIDELEGIBLE_WEB_MAX_MB` |
| Slides | 500 | `SLIDELEGIBLE_WEB_MAX_SLIDES` |
| Uploads kept | 10 | `SLIDELEGIBLE_WEB_KEEP_UPLOADS` |
| Total storage of the temporary folder | No limit | `SLIDELEGIBLE_WEB_STORAGE_LIMIT_MB` |
| Queued or running jobs | 4 (more return 429) | `SLIDELEGIBLE_WEB_MAX_PENDING_JOBS` |

The storage limit counts uploads and the files made from them (corrected decks, previews). When the total is over the limit, the oldest uploads and their files are deleted until it fits. The newest upload is never deleted, so a single deck larger than the limit still works, and uploads with a running job are skipped until the job ends. Set it in `.env` or the environment, for example `SLIDELEGIBLE_WEB_STORAGE_LIMIT_MB=500`.

### Network exposure

The web tool has **no login**. It is built for one person on one machine:

- Run it on `127.0.0.1` (the default for `uvicorn`; for Docker publish `-p 127.0.0.1:8000:8000`).
- It answers only to the host names `127.0.0.1`, `localhost`, and `::1`, which stops DNS rebinding: a web page cannot read it through a name that points at your machine. Add names with `SLIDELEGIBLE_WEB_ALLOWED_HOSTS` (comma-separated) only if you know why.
- It refuses uploads and other writes whose `Origin` is another site, so a page open in the same browser cannot submit files to it.

None of this makes it safe to expose to a network. A shared deployment needs authentication, per-user storage, and renderer isolation first (ADR 003, `docs/web-architecture.md`).

## MCP server

The MCP server reads and writes only inside the folders given with `--allow`. It keeps the latest 8 analyses and the rendered pages of the latest 2 decks in memory, and writes nothing except the corrected files and reports you ask for. It never overwrites a file. Limits: 100 MB and 500 slides by default (`--max-mb`, `--max-slides`). See [`apps/mcp/README.md`](../apps/mcp/README.md).

## Renderers

LibreOffice and ONLYOFFICE convert each deck in a private temporary folder that is deleted after the conversion. The LibreOffice profile is reused while the server runs and deleted when it stops. Renderers are not sandboxed beyond a timeout (`SLIDELEGIBLE_RENDER_TIMEOUT`); use the Docker image if you want them isolated from the rest of your system.
