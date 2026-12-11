FROM ghcr.io/astral-sh/uv:0.13.12 AS uv
FROM python:3.12-slim-bookworm

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        bubblewrap \
        build-essential \
        ca-certificates \
        git \
        procps \
        ripgrep \
    && rm -rf /var/lib/apt/lists/*

COPY --from=uv /uv /usr/local/bin/uv

ENV UV_PROJECT_ENVIRONMENT=/venv \
    UV_CACHE_DIR=/uv-cache \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PATH=/venv/bin:${PATH}

RUN useradd --create-home --uid 1000 collab \
    && mkdir -p /workspace /venv /uv-cache \
    && chown -R collab:collab /workspace /venv /uv-cache \
    && git config --system --add safe.directory /workspace \
    && git config --system user.name "OpenCollab" \
    && git config --system user.email "opencollab@localhost" \
    && git config --system init.defaultBranch main

USER collab
WORKDIR /workspace
CMD ["bash"]
