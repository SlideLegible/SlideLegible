# Local web tool with a known LibreOffice (26.2 on Ubuntu 26.04), CJK and emoji fonts.
#
#   docker build -t slidelegible .
#   docker run --rm -p 127.0.0.1:8000:8000 slidelegible
#
# then open http://127.0.0.1:8000. Publish the port on 127.0.0.1 only: the tool has no
# login (see docs/data-retention.md).

FROM node:22-bookworm-slim AS frontend
WORKDIR /src/apps/web/frontend
COPY apps/web/frontend/package.json apps/web/frontend/package-lock.json ./
RUN npm ci
COPY apps/web/frontend/ ./
RUN npm run build

FROM ghcr.io/astral-sh/uv:0.11.24 AS uv

FROM ubuntu:26.04
ENV DEBIAN_FRONTEND=noninteractive \
    PYTHONUNBUFFERED=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_INSTALL_DIR=/opt/python
RUN apt-get update \
    && apt-get install -y --no-install-recommends libreoffice-impress fonts-noto-cjk fonts-noto-color-emoji ca-certificates \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv

WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
COPY packages ./packages
COPY apps/web/backend ./apps/web/backend
COPY apps/mcp ./apps/mcp
RUN uv sync --locked --no-dev --package slidelegible-web-backend
COPY --from=frontend /src/apps/web/frontend/dist ./apps/web/frontend/dist

RUN useradd --create-home slidelegible
USER slidelegible
ENV SLIDELEGIBLE_RENDERER=libreoffice \
    SLIDELEGIBLE_FRONTEND_DIST=/app/apps/web/frontend/dist
EXPOSE 8000
CMD ["/app/.venv/bin/uvicorn", "slidelegible_web.app:app", "--host", "0.0.0.0", "--port", "8000"]
