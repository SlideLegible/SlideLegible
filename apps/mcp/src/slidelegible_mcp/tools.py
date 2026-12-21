"""Tool logic: turn tool arguments into core calls and core results into short JSON.

Nothing here computes contrast or colors; that all happens in ``slidelegible``.
The functions are synchronous and free of MCP types so they can be tested directly.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from slidelegible import __version__
from slidelegible.analyze import Finding, Status
from slidelegible.api import AnalysisResult, analyze_presentation, apply_corrections
from slidelegible.correct import Suggestion
from slidelegible.errors import (
    CorrectionConflict,
    InvalidInput,
    RenderingFailure,
    RenderingUnavailable,
)
from slidelegible.i18n import LANGS
from slidelegible.policy import PolicyName, get_policy, is_large_text
from slidelegible.pptx.package import PptxPackage
from slidelegible.render import (
    DEFAULT_DPI,
    PageImage,
    Renderer,
    get_renderer,
    render_pptx,
    thumbnail,
)
from slidelegible.report_html import build_html_report

from .config import MAX_ANALYSES, MAX_RENDERED_DECKS, Settings
from .paths import (
    NotFound,
    default_output,
    read_input,
    resolve_input,
    resolve_output,
    write_exact,
    write_new,
)

ProgressFn = Callable[[str, float], None]
ISSUE_STATUSES = (
    Status.FAIL,
    Status.UNKNOWN_BACKGROUND,
    Status.UNCERTAIN_COLOR,
    Status.UNSUPPORTED,
)
MAX_LIST = 50  # longest list returned inline; the rest is read with get_report
MAX_PAGE = 200
NOTE = (
    "Background certainty: 'exact' is read from the file; 'derived' is computed from it with "
    "assumptions (transparency, gradient stops); 'rendered_estimate' is sampled from a rendered "
    "slide; 'unknown' means it could not be measured (no renderer). A verification status of "
    "'estimate' means the fix could not be re-checked from the file alone."
)


def _noop(stage: str, fraction: float) -> None:
    return None


@dataclass
class Analysis:
    id: str
    source: Path
    result: AnalysisResult


def _suggestion_view(s: Suggestion) -> dict[str, Any]:
    return {
        "id": s.id,
        "kind": s.kind,
        "slides": s.slides,
        "affected_slides": s.affected_slides,
        "original": f"#{s.original.hex}" if s.original else None,
        "proposed": f"#{s.proposed.hex}",
        "alpha": s.alpha,
        "target": {"label": s.target.label, "shared": s.target.shared} if s.target else None,
        "before_ratio": None if s.before_ratio is None else round(s.before_ratio, 2),
        "after_ratio": None if s.after_ratio is None else round(s.after_ratio, 2),
        "major": s.major,
        "estimate": s.estimate,
        "depends_on": s.depends_on,
        "rationale": s.rationale,
    }


def _finding_view(f: Finding, suggestions: list[str], unfixed: str | None) -> dict[str, Any]:
    run, bg = f.run, f.run.background
    return {
        "run": run.id,
        "slide": run.slide_index,
        "shape": run.shape_name,
        "excerpt": run.excerpt,
        "size_pt": run.size_pt,
        "bold": run.bold,
        "large_text": is_large_text(run.size_pt, run.bold),
        "text_color": f"#{f.effective_fg.hex}",
        "background": {
            "kind": bg.kind.value,
            "certainty": bg.certainty.value,
            "worst": f"#{f.worst_bg.hex}" if f.worst_bg else None,
        },
        "ratio": None if f.ratio is None else round(f.ratio, 2),
        "apca_lc": None if f.apca is None else round(f.apca, 1),
        "required": f.requirement.to_dict(),
        "status": f.status.value,
        "reason": f.reason,
        "suggestions": suggestions,
        "unfixed_reason": unfixed,
    }


class Workspace:
    """State for one server process: analyses and rendered pages, kept in memory only."""

    def __init__(
        self, settings: Settings, renderer_factory: Callable[[], Renderer | None] = get_renderer
    ) -> None:
        self.settings = settings
        self._renderer_factory = renderer_factory
        self._lock = threading.Lock()
        self._analyses: OrderedDict[str, Analysis] = OrderedDict()
        self._pages: OrderedDict[str, list[PageImage]] = OrderedDict()

    # --- state ---------------------------------------------------------------------

    def _remember(self, analysis: Analysis) -> None:
        with self._lock:
            self._analyses[analysis.id] = analysis
            while len(self._analyses) > MAX_ANALYSES:
                self._analyses.popitem(last=False)

    def _analysis(self, analysis_id: str) -> Analysis:
        with self._lock:
            analysis = self._analyses.get(analysis_id)
            if analysis is not None:
                self._analyses.move_to_end(analysis_id)
        if analysis is None:
            raise NotFound(
                "unknown_analysis",
                f"No analysis {analysis_id!r}. It may have expired (the server keeps the "
                f"latest {MAX_ANALYSES}); run analyze_presentation again.",
            )
        return analysis

    def _cache_pages(self, fingerprint: str, pages: list[PageImage]) -> None:
        with self._lock:
            self._pages[fingerprint] = pages
            while len(self._pages) > MAX_RENDERED_DECKS:
                self._pages.popitem(last=False)

    def _cached_pages(self, fingerprint: str) -> list[PageImage] | None:
        with self._lock:
            pages = self._pages.get(fingerprint)
            if pages is not None:
                self._pages.move_to_end(fingerprint)
            return pages

    # --- tools ---------------------------------------------------------------------

    def analyze(
        self,
        path: str,
        policy: str = PolicyName.COMFORTABLE.value,
        soften: bool = False,
        render: bool = True,
        progress: ProgressFn = _noop,
    ) -> dict[str, Any]:
        source = resolve_input(path, self.settings)
        data = read_input(source, self.settings)
        try:
            chosen = get_policy(policy, soften=soften)
        except ValueError as exc:
            names = ", ".join(p.value for p in PolicyName)
            raise InvalidInput(
                "unknown_policy", f"Unknown policy {policy!r}; use {names}."
            ) from exc
        renderer = self._renderer_factory() if render else None
        result = analyze_presentation(
            data,
            source.name,
            chosen,
            renderer,
            limits=self.settings.limits,
            progress=progress,
        )
        slides = len(result.inspection.slides)
        if len(result.original_pages.pages) == slides:
            self._cache_pages(result.inspection.fingerprint, result.original_pages.pages)
        result.original_pages.pages = []
        analysis = Analysis(secrets.token_urlsafe(9), source, result)
        self._remember(analysis)

        suggestions = result.plan.suggestions
        issue_slides = sorted(
            {f.run.slide_index for f in result.findings if f.status in ISSUE_STATUSES}
        )
        warnings = list(dict.fromkeys(result.inspection.warnings))
        unsupported = result.inspection.unsupported
        return {
            "analysis_id": analysis.id,
            "source": {
                "path": str(source),
                "slides": slides,
                "fingerprint": result.inspection.fingerprint,
            },
            "policy": {"name": chosen.name.value, "soften": chosen.soften},
            "renderer": result.renderer.to_dict() if result.renderer else None,
            "render_error": result.original_pages.error,
            "summary": result.summary(),
            "slides_with_issues": issue_slides,
            "suggestions": [_suggestion_view(s) for s in suggestions[:MAX_LIST]],
            "suggestions_truncated": len(suggestions) > MAX_LIST,
            "unsupported": [u.to_dict() for u in unsupported[:MAX_LIST]],
            "warnings": warnings[:MAX_LIST],
            "core_version": __version__,
            "note": NOTE,
        }

    def report(
        self,
        analysis_id: str,
        slides: list[int] | None = None,
        statuses: list[str] | None = None,
        offset: int = 0,
        limit: int = MAX_LIST,
    ) -> dict[str, Any]:
        analysis = self._analysis(analysis_id)
        result = analysis.result
        if offset < 0 or not 1 <= limit <= MAX_PAGE:
            raise InvalidInput("bad_page", f"Use offset >= 0 and 1 <= limit <= {MAX_PAGE}.")
        try:
            wanted_status = {Status(s) for s in statuses} if statuses else set(ISSUE_STATUSES)
        except ValueError as exc:
            names = ", ".join(s.value for s in Status)
            raise InvalidInput("unknown_status", f"Unknown status; use {names}.") from exc
        wanted_slides = set(slides) if slides else None
        matches = [
            f
            for f in result.findings
            if f.status in wanted_status
            and (wanted_slides is None or f.run.slide_index in wanted_slides)
        ]
        page = matches[offset : offset + limit]

        by_run: dict[str, list[str]] = {}
        for s in result.plan.suggestions:
            for rid in s.run_ids:
                by_run.setdefault(rid, []).append(s.id)
        unfixed = {u.run_id: u.reason for u in result.plan.unfixed}
        findings = [_finding_view(f, by_run.get(f.run.id, []), unfixed.get(f.run.id)) for f in page]
        used = {sid for f in findings for sid in f["suggestions"]}
        suggestions = [_suggestion_view(s) for s in result.plan.suggestions if s.id in used]
        end = offset + len(page)
        return {
            "analysis_id": analysis.id,
            "total": len(matches),
            "offset": offset,
            "next_offset": end if end < len(matches) else None,
            "findings": findings,
            "suggestions": suggestions,
            "note": NOTE,
        }

    def apply(
        self,
        analysis_id: str,
        suggestion_ids: list[str] | None = None,
        output_path: str | None = None,
        html_report: bool = False,
        report_lang: str = "zh-TW",
    ) -> dict[str, Any]:
        analysis = self._analysis(analysis_id)
        result = analysis.result
        if suggestion_ids is not None and not suggestion_ids:
            raise InvalidInput(
                "nothing_selected", "Pick at least one suggestion, or omit the list."
            )
        if html_report and report_lang not in LANGS:
            raise InvalidInput(
                "unknown_language", f"report_lang must be one of {', '.join(LANGS)}."
            )
        self._check_source(analysis)
        if output_path:
            target = resolve_output(output_path, self.settings, ".pptx")
        else:
            default = default_output(analysis.source, self.settings, "slidelegible", ".pptx")
            target = resolve_output(str(default), self.settings, ".pptx", may_exist=True)
        outcome = apply_corrections(result, suggestion_ids, fingerprint=result.package.fingerprint)
        if not outcome.applied:
            reasons = "; ".join(f"{k}: {v}" for k, v in outcome.skipped.items())
            raise InvalidInput("nothing_applied", f"No suggestion could be applied ({reasons}).")
        written = (
            write_exact(target, outcome.data) if output_path else write_new(target, outcome.data)
        )
        report_path = None
        if html_report:
            html = build_html_report(result, outcome.applied, report_lang)
            report_path = write_new(
                written.with_name(f"{written.stem}-report.html"), html.encode("utf-8")
            )
        counts: dict[str, int] = {}
        for check in outcome.verification:
            key = str(check["status"])
            counts[key] = counts.get(key, 0) + 1
        return {
            "analysis_id": analysis.id,
            "output_path": str(written),
            "report_path": str(report_path) if report_path else None,
            "applied": outcome.applied,
            "skipped": outcome.skipped,
            "verification": {
                "counts": counts,
                "items": outcome.verification[:MAX_PAGE],
            },
            "note": NOTE,
        }

    def preview(self, path: str, slide: int) -> tuple[dict[str, Any], bytes]:
        source = resolve_input(path, self.settings)
        data = read_input(source, self.settings)
        fingerprint = hashlib.sha256(data).hexdigest()
        pages = self._cached_pages(fingerprint)
        if pages is None:
            slides = len(PptxPackage(data, self.settings.limits).slide_parts)
            renderer = self._renderer_factory()
            if renderer is None:
                raise RenderingUnavailable(
                    "no_renderer", "No renderer is installed (ONLYOFFICE or LibreOffice)."
                )
            pages = render_pptx(renderer, data, DEFAULT_DPI)
            if len(pages) != slides:
                raise RenderingFailure(
                    "page_count_mismatch",
                    f"The renderer produced {len(pages)} pages for {slides} slides.",
                )
            self._cache_pages(fingerprint, pages)
        if not 1 <= slide <= len(pages):
            raise InvalidInput("bad_slide", f"slide must be between 1 and {len(pages)}.")
        png = thumbnail(pages[slide - 1].png)
        return {"path": str(source), "slide": slide, "slides": len(pages)}, png

    # --- helpers -------------------------------------------------------------------

    def _check_source(self, analysis: Analysis) -> None:
        """Refuse to apply a plan when the source file changed after the analysis."""
        try:
            data = read_input(analysis.source, self.settings)
        except OSError as exc:
            raise CorrectionConflict(
                "stale_plan", "The source file is gone; analyze it again."
            ) from exc
        if hashlib.sha256(data).hexdigest() != analysis.result.package.fingerprint:
            raise CorrectionConflict(
                "stale_plan", "The source file changed after the analysis; analyze it again."
            )
