"""Start the real server over stdio, call its tools, and shut it down."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import anyio
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

TOOLS = {"analyze_presentation", "get_report", "apply_corrections", "render_preview"}


def _params(*args: str) -> StdioServerParameters:
    env = {**os.environ, "SLIDELEGIBLE_RENDERER": "none"}
    return StdioServerParameters(
        command=sys.executable, args=["-m", "slidelegible_mcp", *args], env=env
    )


def test_stdio_session(root: Path, demo: Path, tmp_path: Path) -> None:
    results: dict[str, Any] = {}

    async def session() -> None:
        with anyio.fail_after(60):
            await _run()

    async def _run() -> None:
        async with stdio_client(_params("--allow", str(root))) as (read, write):
            async with ClientSession(read, write) as client:
                init = await client.initialize()
                results["instructions"] = init.instructions
                results["tools"] = {t.name: t for t in (await client.list_tools()).tools}
                results["analysis"] = await client.call_tool(
                    "analyze_presentation", {"path": str(demo)}
                )
                analysis_id = results["analysis"].structuredContent["analysis_id"]
                results["report"] = await client.call_tool(
                    "get_report", {"analysis_id": analysis_id, "limit": 1}
                )
                results["apply"] = await client.call_tool(
                    "apply_corrections", {"analysis_id": analysis_id}
                )
                results["denied"] = await client.call_tool(
                    "analyze_presentation", {"path": str(tmp_path / "x.pptx")}
                )
                results["preview"] = await client.call_tool(
                    "render_preview", {"path": str(demo), "slide": 1}
                )
                results["bad_policy"] = await client.call_tool(
                    "analyze_presentation", {"path": str(demo), "policy": "loud"}
                )

    anyio.run(session)

    assert set(results["tools"]) == TOOLS
    assert str(root.resolve()) in results["instructions"]
    assert results["tools"]["apply_corrections"].annotations.destructiveHint is False
    assert results["tools"]["get_report"].annotations.readOnlyHint is True

    analysis = results["analysis"]
    assert not analysis.isError
    assert analysis.structuredContent["summary"]["fail"] > 0

    report = results["report"].structuredContent
    assert len(report["findings"]) == 1 and report["next_offset"] == 1

    applied = results["apply"].structuredContent
    assert Path(applied["output_path"]).is_file()

    for name, code in (("denied", "path_not_allowed"), ("preview", "no_renderer")):
        result = results[name]
        assert result.isError
        assert result.structuredContent["error"]["code"] == code
        assert code in result.content[0].text
    assert results["bad_policy"].isError  # rejected by the input schema


def test_refuses_to_start_without_allowed_folder() -> None:
    env = {k: v for k, v in os.environ.items() if k != "SLIDELEGIBLE_MCP_ALLOW"}
    proc = subprocess.run(
        [sys.executable, "-m", "slidelegible_mcp"],
        capture_output=True,
        text=True,
        env=env,
        timeout=30,
    )
    assert proc.returncode == 2
    assert "--allow" in proc.stderr
    assert proc.stdout == ""
