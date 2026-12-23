"""In-memory registry plus a private temporary folder for one local server process.

Everything is deleted when the server shuts down (retention policy for the
local single-user deployment).
"""

from __future__ import annotations

import secrets
import shutil
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from slidelegible.api import AnalysisResult, CorrectionResult


def new_id() -> str:
    return secrets.token_urlsafe(12)


@dataclass
class Upload:
    id: str
    filename: str
    path: Path
    slides: int


@dataclass
class Artifact:
    id: str
    path: Path
    media_type: str
    download_name: str | None = None


@dataclass
class Job:
    id: str
    kind: str
    upload_id: str
    status: str = "queued"  # queued | running | completed | failed
    stage: str = "queued"
    progress: float = 0.0
    error: dict[str, str] | None = None
    result: dict[str, Any] | None = None


@dataclass
class AnalysisRecord:
    id: str
    upload_id: str
    result: AnalysisResult
    original_previews: dict[int, str] = field(default_factory=dict)  # slide -> artifact id
    proposed: CorrectionRecord | None = None


@dataclass
class CorrectionRecord:
    id: str
    analysis_id: str
    result: CorrectionResult
    pptx_artifact: str
    previews: dict[int, str] = field(default_factory=dict)
    render_error: str | None = None


class Store:
    def __init__(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="slidelegible-web-"))
        self.lock = threading.Lock()
        self.uploads: dict[str, Upload] = {}
        self.artifacts: dict[str, Artifact] = {}
        self.jobs: dict[str, Job] = {}
        self.analyses: dict[str, AnalysisRecord] = {}
        self.corrections: dict[str, CorrectionRecord] = {}

    def write_artifact(
        self, data: bytes, suffix: str, media_type: str, download_name: str | None = None
    ) -> Artifact:
        artifact_id = new_id()
        path = self.root / f"{artifact_id}{suffix}"
        tmp = path.with_suffix(path.suffix + ".part")
        tmp.write_bytes(data)
        tmp.replace(path)  # atomic finalization
        artifact = Artifact(artifact_id, path, media_type, download_name)
        with self.lock:
            self.artifacts[artifact_id] = artifact
        return artifact

    def new_job(self, kind: str, upload_id: str) -> Job:
        job = Job(new_id(), kind, upload_id)
        with self.lock:
            self.jobs[job.id] = job
        return job

    def pending_jobs(self) -> int:
        with self.lock:
            return sum(1 for j in self.jobs.values() if j.status in ("queued", "running"))

    def evict_uploads(self, keep: int) -> list[str]:
        """Delete all but the newest ``keep`` uploads, with their analyses and files.

        Uploads with a queued or running job are kept until the job ends.
        """
        with self.lock:
            old = list(self.uploads)[: max(len(self.uploads) - keep, 0)]
            return [uid for uid in old if self._evict_locked(uid)]

    def storage_bytes(self) -> int:
        """Size of the uploads and generated files currently on disk."""
        with self.lock:
            return self._storage_locked()

    def enforce_storage_limit(self, max_bytes: int) -> list[str]:
        """Delete the oldest uploads until the stored files fit in ``max_bytes``.

        The newest upload is never deleted, so the file just sent stays usable even
        when it alone is larger than the limit. Uploads with a queued or running job
        are skipped until the job ends.
        """
        removed: list[str] = []
        with self.lock:
            while self._storage_locked() > max_bytes:
                candidates = list(self.uploads)[:-1]  # oldest first, newest excluded
                victim = next((uid for uid in candidates if self._evict_locked(uid)), None)
                if victim is None:
                    break
                removed.append(victim)
        return removed

    def _storage_locked(self) -> int:
        paths = [u.path for u in self.uploads.values()] + [a.path for a in self.artifacts.values()]
        return sum(p.stat().st_size for p in paths if p.exists())

    def _evict_locked(self, upload_id: str) -> bool:
        """Delete one upload with its analyses and files. Returns False if it is busy."""
        busy = {j.upload_id for j in self.jobs.values() if j.status in ("queued", "running")}
        if upload_id in busy or upload_id not in self.uploads:
            return False
        upload = self.uploads.pop(upload_id)
        upload.path.unlink(missing_ok=True)
        for aid in [a.id for a in self.analyses.values() if a.upload_id == upload_id]:
            record = self.analyses.pop(aid)
            artifacts = set(record.original_previews.values())
            for cid in [c.id for c in self.corrections.values() if c.analysis_id == aid]:
                correction = self.corrections.pop(cid)
                artifacts |= {correction.pptx_artifact, *correction.previews.values()}
            for art in artifacts:
                artifact = self.artifacts.pop(art, None)
                if artifact is not None:
                    artifact.path.unlink(missing_ok=True)
        for jid in [j.id for j in self.jobs.values() if j.upload_id == upload_id]:
            del self.jobs[jid]
        return True

    def cleanup(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)
