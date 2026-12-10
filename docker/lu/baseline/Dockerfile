ARG PYTHON_IMAGE=docker.io/library/python:3.12-slim-bookworm
FROM ghcr.io/astral-sh/uv:0.13.12 AS uv
FROM ${PYTHON_IMAGE}

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates git ripgrep \
    && rm -rf /var/lib/apt/lists/*
COPY --from=uv /uv /usr/local/bin/uv
WORKDIR /opt/opencollab
COPY pyproject.toml uv.lock README.md LICENSE NOTICE THIRD_PARTY_NOTICES.md ./
COPY opencollab/ ./opencollab/
COPY configs/team.collab.yaml configs/team.example.yaml configs/.env.example ./configs/
RUN uv sync --locked --no-dev --no-editable --no-cache --python /usr/local/bin/python3

ENV PATH="/opt/opencollab/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1
RUN useradd --create-home --uid 1000 collab \
    && mkdir -p /workspace \
    && chown collab:collab /workspace \
    && git config --system --add safe.directory /workspace
USER collab
RUN git config --global user.name OpenCollab \
    && git config --global user.email opencollab@localhost
WORKDIR /workspace
ENTRYPOINT ["opencollab"]
CMD ["--help"]
