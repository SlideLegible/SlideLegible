"""The Web API and the MCP server give the same results for the same deck and policy."""

from __future__ import annotations

import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import decks
import pytest
from fastapi.testclient import TestClient
from slidelegible_mcp.config import Settings
from slidelegible_mcp.tools import Workspace


@pytest.fixture()
def web(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    monkeypatch.setenv("SLIDELEGIBLE_RENDERER", "none")
    monkeypatch.setenv("SLIDELEGIBLE_WEB_ALLOWED_HOSTS", "testserver")
    from slidelegible_web.app import app

    with TestClient(app) as client:
        yield client


def _wait(client: TestClient, job_id: str) -> dict[str, Any]:
    for _ in range(400):
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] in ("completed", "failed"):
            assert job["status"] == "completed", job
            return dict(job["result"])
        time.sleep(0.05)
    raise AssertionError("job did not finish")


@pytest.mark.parametrize("policy", ["comfortable", "projector", "strict_aaa"])
@pytest.mark.parametrize("soften", [False, True])
def test_same_analysis_and_same_output(
    web: TestClient, tmp_path: Path, policy: str, soften: bool
) -> None:
    data = decks.demo_deck()
    deck = tmp_path / "demo.pptx"
    deck.write_bytes(data)

    # Web
    files = {"file": ("demo.pptx", data, "application/octet-stream")}
    upload = web.post("/api/v1/presentations", files=files).json()["id"]
    job = web.post(
        f"/api/v1/presentations/{upload}/analysis", json={"policy": policy, "soften": soften}
    ).json()
    analysis = web.get(f"/api/v1/analyses/{_wait(web, job['job_id'])['analysis_id']}").json()
    report = analysis["report"]
    web_pptx = web.get(f"/api/v1/artifacts/{analysis['proposed']['pptx_artifact']}").content

    # MCP
    ws = Workspace(Settings.create([str(tmp_path)]), lambda: None)
    mcp = ws.analyze(str(deck), policy, soften)
    details = ws.report(
        mcp["analysis_id"],
        statuses=[
            "pass",
            "fail",
            "decorative",
            "unsupported",
            "unknown_background",
            "uncertain_color",
        ],
        limit=200,
    )
    mcp_out = Path(ws.apply(mcp["analysis_id"])["output_path"]).read_bytes()

    assert mcp["summary"] == report["summary"]
    assert mcp["policy"] == {"name": policy, "soften": report["policy"]["soften_extremes"]}
    web_plan = [(s["id"], s["kind"], s["proposed"]) for s in report["plan"]["suggestions"]]
    mcp_plan = [(s["id"], s["kind"], s["proposed"]) for s in mcp["suggestions"]]
    assert mcp_plan == web_plan
    web_findings = {(f["run"]["id"], f["status"], f["ratio"]) for f in report["findings"]}
    mcp_findings = {(f["run"], f["status"], f["ratio"]) for f in details["findings"]}
    assert mcp_findings == web_findings
    assert mcp_out == web_pptx
