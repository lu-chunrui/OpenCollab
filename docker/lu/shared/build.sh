#!/bin/sh
set -eu
here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
framework=$(CDPATH= cd -- "$here/../../../OpenCollab-main" && pwd)
stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT

# Stage only the framework package, its build inputs and the public team configuration.
mkdir -p "$stage/src" "$stage/dist" "$stage/configs" "$stage/scripts"
for file in pyproject.toml README.md LICENSE NOTICE THIRD_PARTY_NOTICES.md; do
    cp "$framework/$file" "$stage/src/"
done
cp -R "$framework/opencollab" "$stage/src/"
find "$stage/src/opencollab" -type d -name __pycache__ -prune -exec rm -rf -- {} +
cp "$framework/uv.lock" "$stage/"
cp "$framework/configs/team.collab.yaml" "$framework/configs/team.example.yaml" "$framework/configs/.env.example" "$stage/configs/"
cp "$framework/scripts/run_collab_team.py" "$stage/scripts/"
"${UV_BIN:-uv}" build --wheel --out-dir "$stage/dist" "$stage/src"
rm -rf -- "$stage/src"
docker build -t lu:shared -f "$here/Dockerfile" "$stage"
