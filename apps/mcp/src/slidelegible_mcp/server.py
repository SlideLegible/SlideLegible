"""MCP server: registers the tools and maps results and errors onto MCP.

Run it over stdio (the only transport for now, ADR 003)::

    uv run slidelegible-mcp --allow /path/to/decks
"""

from __future__ import annotations

import base64
import json
import logging
from collections.abc import Callable
from typing import Annotated, Any, Literal, TypeVar

import anyio
import anyio.from_thread
import anyio.to_thread
from mcp.server.fastmcp import Context, FastMCP
from mcp.types import CallToolResult, ImageContent, TextContent, ToolAnnotations
from pydantic import Field
from slidelegible.errors import SlideLegibleError
from slidelegible.render import Renderer, get_renderer, release_renderers

from .config import MAX_ANALYSES, Settings
from .tools import MAX_LIST, MAX_PAGE, Workspace

log = logging.getLogger("slidelegible_mcp")
T = TypeVar("T")

PolicyArg = Literal["comfortable", "projector", "strict_aaa"]
StatusArg = Literal[
    "fail", "pass", "decorative", "unsupported", "unknown_background", "uncertain_color"
]

INSTRUCTIONS = """\
SlideLegible checks text contrast in PowerPoint (.pptx) files and fixes it with small color changes.

Typical flow: analyze_presentation -> (get_report for details) -> apply_corrections with the
suggestion ids the user agrees to -> render_preview to show a slide.

Rules: only files inside the allowed folders can be read or written: {roots}. The source file
is never changed; corrected decks are written as new files. Policies: comfortable (default,
WCAG 4.5:1 plus APCA), projector (7:1 normal / 4.5:1 large), strict_aaa (same numbers, no
softening of pure black and white). The server keeps the latest {keep} analyses in memory.
"""


def _ok(
    data: dict[str, Any], extra: list[TextContent | ImageContent] | None = None
) -> CallToolResult:
    text = TextContent(type="text", text=json.dumps(data, ensure_ascii=False))
    return CallToolResult(content=[text, *(extra or [])], structuredContent=data)


def _error(error: dict[str, str]) -> CallToolResult:
    text = TextContent(type="text", text=f"[{error['code']}] {error['message']}")
    return CallToolResult(content=[text], structuredContent={"error": error}, isError=True)


class Server:
    def __init__(
        self, settings: Settings, renderer_factory: Callable[[], Renderer | None] = get_renderer
    ) -> None:
        self.workspace = Workspace(settings, renderer_factory)
        # Renderers and the package code are not built for parallel jobs: run one at a time.
        self._limiter = anyio.CapacityLimiter(1)
        roots = ", ".join(str(r) for r in settings.roots)
        self.mcp = FastMCP(
            "slidelegible", instructions=INSTRUCTIONS.format(roots=roots, keep=MAX_ANALYSES)
        )
        self._register()

    async def _call(self, work: Callable[[], T]) -> T | CallToolResult:
        try:
            return await anyio.to_thread.run_sync(work, limiter=self._limiter)
        except SlideLegibleError as exc:
            return _error(exc.to_dict())
        except Exception:
            log.exception("tool failed")
            return _error(
                {
                    "category": "internal",
                    "code": "internal_error",
                    "message": "Unexpected error; see the server log.",
                }
            )

    def _register(self) -> None:
        mcp = self.mcp
        ws = self.workspace

        @mcp.tool(
            annotations=ToolAnnotations(
                title="Analyze presentation contrast", readOnlyHint=True, openWorldHint=False
            )
        )
        async def analyze_presentation(
            path: Annotated[str, Field(description="Path of a .pptx inside an allowed folder.")],
            ctx: Context,  # type: ignore[type-arg]
            policy: Annotated[PolicyArg, Field(description="Contrast policy.")] = "comfortable",
            soften: Annotated[
                bool,
                Field(description="Also suggest softening pure black/white (not in strict_aaa)."),
            ] = False,
            render: Annotated[
                bool,
                Field(
                    description="Render slides to measure picture/gradient backgrounds and enable "
                    "previews. Slower; skipped automatically when no renderer is installed."
                ),
            ] = True,
        ) -> CallToolResult:
            """Find text with too little contrast and plan corrections.

            Returns an analysis_id, a summary, the slides with issues, and up to 50 suggestions
            (use get_report for the rest). Nothing is written to disk.
            """

            def progress(stage: str, fraction: float) -> None:
                try:
                    anyio.from_thread.run(ctx.report_progress, fraction * 100, 100, stage)
                except Exception:  # progress is best effort
                    pass

            result = await self._call(lambda: ws.analyze(path, policy, soften, render, progress))
            return result if isinstance(result, CallToolResult) else _ok(result)

        @mcp.tool(
            annotations=ToolAnnotations(
                title="Read analysis details",
                readOnlyHint=True,
                idempotentHint=True,
                openWorldHint=False,
            )
        )
        async def get_report(
            analysis_id: str,
            slides: Annotated[
                list[int] | None, Field(description="Only these slide numbers (1-based).")
            ] = None,
            status: Annotated[
                list[StatusArg] | None,
                Field(
                    description="Only these statuses. Default: every status except pass and "
                    "decorative."
                ),
            ] = None,
            offset: Annotated[int, Field(ge=0)] = 0,
            limit: Annotated[int, Field(ge=1, le=MAX_PAGE)] = MAX_LIST,
        ) -> CallToolResult:
            """Page through the findings of an analysis, with the suggestions that fix them.

            Each finding is one run of text: excerpt, colors, contrast ratio, APCA, the
            requirement, status, and the ids of suggestions that would fix it.
            """
            result = await self._call(
                lambda: ws.report(analysis_id, slides, list(status or []), offset, limit)
            )
            return result if isinstance(result, CallToolResult) else _ok(result)

        @mcp.tool(
            annotations=ToolAnnotations(
                title="Write a corrected copy",
                readOnlyHint=False,
                destructiveHint=False,
                idempotentHint=False,
                openWorldHint=False,
            )
        )
        async def apply_corrections(
            analysis_id: str,
            suggestion_ids: Annotated[
                list[str] | None,
                Field(description="Suggestions to apply. Omit to apply all of them."),
            ] = None,
            output_path: Annotated[
                str | None,
                Field(
                    description="New .pptx path inside an allowed folder; must not exist. Default: "
                    "<name>-slidelegible.pptx next to the source (or in the output folder), "
                    "numbered if taken."
                ),
            ] = None,
            html_report: Annotated[
                bool, Field(description="Also write an HTML report next to the output.")
            ] = False,
            report_lang: Literal["zh-TW", "en"] = "zh-TW",
        ) -> CallToolResult:
            """Apply chosen suggestions and save the result as a new file.

            The source is never modified. Fails with stale_plan if the source changed since the
            analysis. Suggestions whose depends_on is not selected are skipped and listed.
            """
            result = await self._call(
                lambda: ws.apply(analysis_id, suggestion_ids, output_path, html_report, report_lang)
            )
            return result if isinstance(result, CallToolResult) else _ok(result)

        @mcp.tool(
            annotations=ToolAnnotations(
                title="Preview a slide",
                readOnlyHint=True,
                idempotentHint=True,
                openWorldHint=False,
            )
        )
        async def render_preview(
            path: Annotated[
                str, Field(description="A .pptx inside an allowed folder (source or corrected).")
            ],
            slide: Annotated[int, Field(ge=1, description="Slide number, 1-based.")],
        ) -> CallToolResult:
            """Render one slide as a PNG image. Needs ONLYOFFICE or LibreOffice.

            The first preview of a file renders the whole deck (can take a minute); later
            slides of the same file are fast.
            """
            result = await self._call(lambda: ws.preview(path, slide))
            if isinstance(result, CallToolResult):
                return result
            info, png = result
            image = ImageContent(
                type="image", data=base64.b64encode(png).decode("ascii"), mimeType="image/png"
            )
            return _ok(info, [image])


def run(settings: Settings) -> None:
    server = Server(settings)
    try:
        server.mcp.run("stdio")
    finally:
        release_renderers()
