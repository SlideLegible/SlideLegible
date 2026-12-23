"""Limits, cleanup, and the local-only checks of the web API."""

from __future__ import annotations

import time
from collections.abc import Iterator
from typing import Any

import decks
import pytest
from fastapi.testclient import TestClient


def _client(monkeypatch: pytest.MonkeyPatch, **env: str) -> Iterator[TestClient]:
    monkeypatch.setenv("SLIDELEGIBLE_RENDERER", "none")
    monkeypatch.setenv("SLIDELEGIBLE_WEB_ALLOWED_HOSTS", "testserver")
    for name, value in env.items():
        monkeypatch.setenv(f"SLIDELEGIBLE_WEB_{name}", value)
    from slidelegible_web.app import app

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def client(monkeypatch: pytest.MonkeyPatch) -> Iterator[TestClient]:
    yield from _client(monkeypatch)


def _upload(client: TestClient, data: bytes) -> Any:
    files = {"file": ("demo.pptx", data, "application/octet-stream")}
    return client.post("/api/v1/presentations", files=files)


def _wait(client: TestClient, job_id: str) -> dict[str, Any]:
    for _ in range(200):
        job = client.get(f"/api/v1/jobs/{job_id}").json()
        if job["status"] in ("completed", "failed"):
            return dict(job)
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_file_size_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    for client in _client(monkeypatch, MAX_MB="0.01"):
        assert client.get("/api/v1/capabilities").json()["limits"]["max_file_bytes"] == 10485
        response = _upload(client, decks.demo_deck())
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "file_too_large"


def test_slide_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    for client in _client(monkeypatch, MAX_SLIDES="2"):
        response = _upload(client, decks.demo_deck())
        assert response.status_code == 413
        assert response.json()["error"]["code"] == "too_many_slides"
        assert _upload(client, decks.deck_basic()).status_code == 200


def test_old_uploads_and_their_files_are_deleted(monkeypatch: pytest.MonkeyPatch) -> None:
    from slidelegible_web import app as web

    for client in _client(monkeypatch, KEEP_UPLOADS="2"):
        first = _upload(client, decks.deck_basic()).json()["id"]
        job = client.post(f"/api/v1/presentations/{first}/analysis", json={}).json()
        analysis_id = _wait(client, job["job_id"])["result"]["analysis_id"]
        pptx = client.get(f"/api/v1/analyses/{analysis_id}").json()["proposed"]["pptx_artifact"]
        files = {p.name for p in web.store.root.iterdir()}
        assert any(first in f for f in files) and any(pptx in f for f in files)

        _upload(client, decks.deck_basic())
        _upload(client, decks.deck_basic())

        assert client.get(f"/api/v1/analyses/{analysis_id}").status_code == 404
        assert client.get(f"/api/v1/artifacts/{pptx}").status_code == 404
        assert client.get(f"/api/v1/jobs/{job['job_id']}").status_code == 404
        names = {p.name for p in web.store.root.iterdir()}
        assert not any(first in n or pptx in n for n in names)
        assert len(web.store.uploads) == 2


def test_oldest_uploads_are_deleted_to_fit_storage_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    from slidelegible_web import app as web

    size = len(decks.deck_basic())
    limit_mb = f"{2.5 * size / 1048576:.6f}"  # room for two decks, not three
    for client in _client(monkeypatch, STORAGE_LIMIT_MB=limit_mb):
        limit = client.get("/api/v1/capabilities").json()["limits"]["max_storage_bytes"]
        assert limit == int(float(limit_mb) * 1048576)
        ids = [_upload(client, decks.deck_basic()).json()["id"] for _ in range(3)]
        assert list(web.store.uploads) == ids[1:]
        assert web.store.storage_bytes() <= limit
        assert client.post(f"/api/v1/presentations/{ids[0]}/analysis", json={}).status_code == 404


def test_newest_upload_is_kept_even_if_it_alone_exceeds_storage_limit(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from slidelegible_web import app as web

    size = len(decks.deck_basic())
    for client in _client(monkeypatch, STORAGE_LIMIT_MB=f"{size / 2 / 1048576:.6f}"):
        first = _upload(client, decks.deck_basic()).json()["id"]
        second = _upload(client, decks.deck_basic()).json()["id"]
        assert list(web.store.uploads) == [second]
        assert first not in web.store.uploads


def test_no_storage_limit_by_default(client: TestClient) -> None:
    limits = client.get("/api/v1/capabilities").json()["limits"]
    assert limits["max_storage_bytes"] is None


def test_too_many_pending_jobs(client: TestClient, monkeypatch: pytest.MonkeyPatch) -> None:
    from slidelegible_web import app as web

    upload = _upload(client, decks.deck_basic()).json()["id"]
    monkeypatch.setattr(web.store, "pending_jobs", lambda: 99)
    response = client.post(f"/api/v1/presentations/{upload}/analysis", json={})
    assert response.status_code == 429
    assert response.json()["detail"]["code"] == "too_many_jobs"


def test_other_host_names_are_refused(client: TestClient) -> None:
    for host in ("evil.example", "127.0.0.1.evil.example:8000", ""):
        response = client.get("/api/v1/capabilities", headers={"host": host})
        assert response.status_code == 421, host
    for host in ("127.0.0.1:8000", "localhost:5173", "[::1]:8000", "testserver"):
        assert client.get("/api/v1/capabilities", headers={"host": host}).status_code == 200


def test_writes_from_other_sites_are_refused(client: TestClient) -> None:
    files = {"file": ("demo.pptx", decks.deck_basic(), "application/octet-stream")}
    for origin in ("https://evil.example", "null"):
        response = client.post("/api/v1/presentations", files=files, headers={"origin": origin})
        assert response.status_code == 403, origin
        assert response.json()["error"]["code"] == "origin_not_allowed"
    ok = client.post(
        "/api/v1/presentations", files=files, headers={"origin": "http://127.0.0.1:5173"}
    )
    assert ok.status_code == 200
    # Reads are not blocked by Origin (the browser's CORS rules already hide the answer).
    assert (
        client.get("/api/v1/capabilities", headers={"origin": "https://x.example"}).status_code
        == 200
    )
