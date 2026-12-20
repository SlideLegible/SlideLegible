"""Tool results match the core and the server never changes the source."""

from __future__ import annotations

import hashlib
from pathlib import Path

import decks
import pytest
from conftest import BlankRenderer
from pptx import Presentation
from slidelegible.api import analyze_presentation
from slidelegible.errors import CorrectionConflict, InvalidInput, RenderingUnavailable
from slidelegible.policy import get_policy
from slidelegible_mcp.config import MAX_ANALYSES, Settings
from slidelegible_mcp.paths import NotFound, PermissionDenied
from slidelegible_mcp.tools import Workspace


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.mark.parametrize("policy", ["comfortable", "projector", "strict_aaa"])
def test_analysis_matches_core(workspace: Workspace, demo: Path, policy: str) -> None:
    out = workspace.analyze(str(demo), policy, render=False)
    core = analyze_presentation(demo.read_bytes(), demo.name, get_policy(policy))
    assert out["summary"] == core.summary()
    assert [s["id"] for s in out["suggestions"]] == [s.id for s in core.plan.suggestions][:50]
    assert out["source"]["fingerprint"] == core.inspection.fingerprint
    assert out["renderer"] is None
    assert out["summary"]["fail"] > 0


def test_report_pages_and_filters(workspace: Workspace, demo: Path) -> None:
    analysis_id = workspace.analyze(str(demo), render=False)["analysis_id"]
    full = workspace.report(analysis_id, limit=200)
    assert full["total"] == len(full["findings"]) > 2
    assert {f["status"] for f in full["findings"]} <= {
        "fail",
        "unsupported",
        "unknown_background",
        "uncertain_color",
    }
    first = workspace.report(analysis_id, limit=2)
    second = workspace.report(analysis_id, offset=first["next_offset"], limit=2)
    assert [f["run"] for f in first["findings"] + second["findings"]] == [
        f["run"] for f in full["findings"][:4]
    ]
    # Every suggestion a finding points to is included in the page.
    listed = {s["id"] for s in first["suggestions"]}
    assert {sid for f in first["findings"] for sid in f["suggestions"]} == listed

    slide = full["findings"][0]["slide"]
    only = workspace.report(analysis_id, slides=[slide], statuses=["fail", "pass"], limit=200)
    assert {f["slide"] for f in only["findings"]} == {slide}
    assert any(
        f["status"] == "pass" for f in workspace.report(analysis_id, statuses=["pass"])["findings"]
    )
    with pytest.raises(InvalidInput):
        workspace.report(analysis_id, statuses=["nope"])


def test_apply_writes_a_new_file(workspace: Workspace, demo: Path) -> None:
    before = _sha(demo)
    analysis = workspace.analyze(str(demo), render=False)
    out = workspace.apply(analysis["analysis_id"], html_report=True, report_lang="en")
    written = Path(out["output_path"])
    assert written.name == "demo-slidelegible.pptx" and written.parent == demo.parent
    assert Path(out["report_path"]).read_text(encoding="utf-8").startswith("<!")
    assert _sha(demo) == before
    assert len(Presentation(str(written)).slides) == analysis["source"]["slides"]
    assert out["applied"] == [s["id"] for s in analysis["suggestions"]]
    assert out["verification"]["counts"].get("fail", 0) == 0

    # Same request again: a second, numbered file; nothing is overwritten.
    again = workspace.apply(analysis["analysis_id"])
    assert Path(again["output_path"]).name == "demo-slidelegible-2.pptx"
    assert _sha(written) == _sha(Path(again["output_path"]))  # deterministic


def test_apply_selected_and_unknown(workspace: Workspace, demo: Path) -> None:
    analysis = workspace.analyze(str(demo), render=False)
    first = analysis["suggestions"][0]["id"]
    out = workspace.apply(analysis["analysis_id"], [first, "nope"], output_path="one.pptx")
    assert out["applied"] == [first]
    assert out["skipped"] == {"nope": "unknown_suggestion"}
    assert Path(out["output_path"]) == demo.parent.resolve() / "one.pptx"
    with pytest.raises(InvalidInput) as exc:
        workspace.apply(analysis["analysis_id"], [first], output_path="one.pptx")
    assert exc.value.code == "output_exists"
    with pytest.raises(InvalidInput):
        workspace.apply(analysis["analysis_id"], [])
    with pytest.raises(InvalidInput) as exc:
        workspace.apply(analysis["analysis_id"], ["nope"])
    assert exc.value.code == "nothing_applied"


def test_apply_to_output_dir(root: Path, demo: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    ws = Workspace(Settings.create([str(root)], output_dir=str(out_dir)), lambda: None)
    out = ws.apply(ws.analyze(str(demo))["analysis_id"])
    assert Path(out["output_path"]).parent == out_dir.resolve()
    with pytest.raises(PermissionDenied):
        ws.apply(ws.analyze(str(demo))["analysis_id"], output_path=str(tmp_path / "x.pptx"))


def test_stale_plan_is_refused(workspace: Workspace, demo: Path) -> None:
    analysis_id = workspace.analyze(str(demo), render=False)["analysis_id"]
    demo.write_bytes(decks.deck_basic())
    with pytest.raises(CorrectionConflict) as exc:
        workspace.apply(analysis_id)
    assert exc.value.code == "stale_plan"
    demo.unlink()
    with pytest.raises(CorrectionConflict):
        workspace.apply(analysis_id)


def test_old_analyses_expire(workspace: Workspace, demo: Path) -> None:
    demo.write_bytes(decks.deck_basic())
    ids = [
        workspace.analyze(str(demo), render=False)["analysis_id"] for _ in range(MAX_ANALYSES + 1)
    ]
    with pytest.raises(NotFound):
        workspace.report(ids[0])
    workspace.report(ids[-1])


def test_bad_arguments(workspace: Workspace, demo: Path, root: Path) -> None:
    with pytest.raises(InvalidInput):
        workspace.analyze(str(demo), "loud")
    (root / "broken.pptx").write_bytes(b"not a zip")
    with pytest.raises(InvalidInput) as exc:
        workspace.analyze("broken.pptx")
    assert exc.value.code == "not_a_zip"


def test_preview_renders_once_per_file(
    workspace: Workspace, demo: Path, renderer: BlankRenderer
) -> None:
    info, png = workspace.preview(str(demo), 2)
    assert png.startswith(b"\x89PNG")
    assert info["slide"] == 2 and info["slides"] == 8
    workspace.preview(str(demo), 3)
    assert renderer.calls == 1
    with pytest.raises(InvalidInput):
        workspace.preview(str(demo), 99)


def test_analysis_with_renderer_fills_the_preview_cache(
    workspace: Workspace, demo: Path, renderer: BlankRenderer
) -> None:
    out = workspace.analyze(str(demo))
    assert out["renderer"]["name"] == "fake"
    calls = renderer.calls
    workspace.preview(str(demo), 1)
    assert renderer.calls == calls


def test_preview_without_renderer(settings: Settings, demo: Path) -> None:
    with pytest.raises(RenderingUnavailable):
        Workspace(settings, lambda: None).preview(str(demo), 1)


def test_note_names_every_certainty() -> None:
    from slidelegible.model import Certainty
    from slidelegible_mcp.tools import NOTE

    assert all(f"'{c.value}'" in NOTE for c in Certainty)
