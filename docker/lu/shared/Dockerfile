FROM lu:baseline

USER root
WORKDIR /opt/opencollab
COPY uv.lock /tmp/shared-uv.lock
COPY dist/*.whl /tmp/shared-wheel/
RUN python -c "from pathlib import Path; assert Path('uv.lock').read_text() == Path('/tmp/shared-uv.lock').read_text(), 'Runtime dependency lock differs from baseline'" \
    && uv pip install --python /opt/opencollab/.venv/bin/python --offline --no-deps --reinstall /tmp/shared-wheel/*.whl \
    && uv pip check --python /opt/opencollab/.venv/bin/python \
    && rm -rf /tmp/shared-wheel /tmp/shared-uv.lock /opt/opencollab/opencollab
COPY configs/team.collab.yaml configs/team.example.yaml configs/.env.example ./configs/
COPY scripts/run_collab_team.py ./scripts/
USER collab
WORKDIR /workspace
ENTRYPOINT ["/opt/opencollab/.venv/bin/python", "/opt/opencollab/scripts/run_collab_team.py", "--workspace", "/workspace"]
CMD ["--help"]
