"""Limits for the local web tool, read from environment variables when the server starts."""

from __future__ import annotations

import os
from dataclasses import dataclass, field

from slidelegible.pptx.package import (
    DEFAULT_MAX_FILE_BYTES,
    DEFAULT_MAX_SLIDES,
    PackageLimits,
    adapter_limits,
)

LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def _number(name: str, default: float) -> float:
    value = _optional_number(name)
    return default if value is None else value


def _optional_number(name: str) -> float | None:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return None
    value = float(raw)
    if value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


@dataclass(frozen=True)
class WebSettings:
    max_bytes: int = DEFAULT_MAX_FILE_BYTES
    max_slides: int = DEFAULT_MAX_SLIDES
    keep_uploads: int = 10  # older uploads and everything made from them are deleted
    # Total size of the temporary folder (uploads plus generated files). None means no
    # size limit; when set, the oldest uploads are deleted until the total fits again.
    max_storage_bytes: int | None = None
    max_pending_jobs: int = 4
    # Host names the browser may use to reach the server. Requests for any other host
    # (DNS rebinding) and writes from another site's page (Origin) are refused.
    allowed_hosts: tuple[str, ...] = field(default=LOCAL_HOSTS)

    @property
    def limits(self) -> PackageLimits:
        return adapter_limits(self.max_slides)

    @classmethod
    def from_env(cls) -> WebSettings:
        extra = os.environ.get("SLIDELEGIBLE_WEB_ALLOWED_HOSTS", "")
        hosts = LOCAL_HOSTS + tuple(h.strip().lower() for h in extra.split(",") if h.strip())
        storage_mb = _optional_number("SLIDELEGIBLE_WEB_STORAGE_LIMIT_MB")
        return cls(
            max_bytes=int(
                _number("SLIDELEGIBLE_WEB_MAX_MB", DEFAULT_MAX_FILE_BYTES / 1048576) * 1048576
            ),
            max_slides=int(_number("SLIDELEGIBLE_WEB_MAX_SLIDES", DEFAULT_MAX_SLIDES)),
            keep_uploads=int(_number("SLIDELEGIBLE_WEB_KEEP_UPLOADS", 10)),
            max_storage_bytes=None if storage_mb is None else int(storage_mb * 1048576),
            max_pending_jobs=int(_number("SLIDELEGIBLE_WEB_MAX_PENDING_JOBS", 4)),
            allowed_hosts=hosts,
        )

    def host_allowed(self, host: str) -> bool:
        """``host`` is a Host header or URL netloc, with an optional port."""
        host = host.strip().lower()
        if host.startswith("["):  # [::1]:8000
            name = host[1:].split("]", 1)[0]
        else:
            name = host.rsplit(":", 1)[0] if host.count(":") == 1 else host
        return name in self.allowed_hosts
