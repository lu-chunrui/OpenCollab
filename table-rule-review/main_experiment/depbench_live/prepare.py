"""Materialize pinned DepBench source and score the upgrade without/with its oracle."""

import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile


ASSETS = Path(os.environ.get("DEP_ASSETS", Path(__file__).resolve().parent)).resolve()
CACHE = Path(os.environ.get("DEP_CACHE", "/tmp/lu-depbench-dec11"))
IMAGE = "lu:baseline"
CASES = {
    "telegram": ("python-telegram-bot__python-telegram-bot__4024", "telegram", "httpx", "0.25.2", "0.26.0",
                 ["httpx[http2,socks]==0.26.0", "pytest==7.4.3", "pytest-asyncio==0.21.1", "pytest-xdist==3.5.0",
                  "flaky", "beautifulsoup4", "cryptography", "aiolimiter~=1.1.0", "tornado~=6.4",
                  "cachetools~=5.3.2", "APScheduler~=3.10.4", "pytz"],
                 ["tests/ext/test_applicationbuilder.py::TestApplicationBuilder::test_default_values",
                  "tests/ext/test_applicationbuilder.py::TestApplicationBuilder::test_all_bot_args_custom",
                  "tests/request/test_request.py::TestHTTPXRequestWithoutRequest::test_init"]),
    "iceberg": ("apache__iceberg-python__159", "pyiceberg", "pydantic", "2.4.2", "2.5.2",
                ["pydantic==2.5.2", "pytest==7.4.3", "pytest-mock", "click", "rich", "strictyaml", "mmhash3",
                 "requests", "sortedcontainers", "fsspec<2024", "pyparsing<3.1.2", "zstandard", "requests-mock",
                 "aiobotocore[boto3]", "aiohttp", "moto<5", "pyarrow==17.0.0", "numpy<2", "sqlalchemy"],
                ["tests/cli/test_console.py"]),
    "sqlframe": ("eakmanrq__sqlframe__200", "sqlframe", "sqlglot", "25.28.0", "25.31.4",
                 ["sqlglot==25.31.4", "prettytable<3.12.1", "pytest>=8.2,<8.4", "pytest-xdist>=3.6,<3.7", "pip",
                  "findspark", "duckdb>=1,<1.2", "pandas<3", "pyarrow==17.0.0", "numpy<2",
                  "databricks-sql-connector", "typing_extensions>=4.8,<5"],
                 ["tests/unit/standalone/test_functions.py::test_invoke_anonymous",
                  "tests/unit/standalone/test_functions.py::test_regexp_extract_all"]),
}


def run(args, *, cwd=None, check=True, timeout=180, data=None):
    result = subprocess.run(args, cwd=cwd, input=data, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=timeout)
    if check and result.returncode:
        raise RuntimeError(result.stdout.decode(errors="replace")[-3500:])
    return result


def git(repo, *args, data=None):
    return run(["git", "-c", "core.autocrlf=false", "-c", "user.name=DepBench", "-c", "user.email=local@example.invalid",
                *args], cwd=repo, data=data).stdout


def task_dir(case):
    return ASSETS / "dataset" / "tasks" / CASES[case][0]


def base_dir(case):
    return CACHE / case / "base"


def seed(case):
    base = base_dir(case)
    if not (base / ".git").is_dir():
        root = base.parent
        root.mkdir(parents=True, exist_ok=True)
        with tarfile.open(ASSETS / f"{case}-source.tar.gz") as archive:
            first = archive.getmembers()[0].name.rstrip("/")
            archive.extractall(root, filter="data")
        (root / first).rename(base)
        git(base, "init", "-q")
        git(base, "add", ".")
        git(base, "commit", "-qm", f"Pinned DepBench source {first.rsplit('-', 1)[-1]}")
    return base


def docker(args, *, writable=(), readonly=(), environment=None, timeout=180, check=True):
    command = ["docker", "run", "--rm", "--network", "none", "--user", "0:0",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges"]
    for source, dest in writable:
        command += ["-v", f"{source}:{dest}"]
    for source, dest in readonly:
        command += ["-v", f"{source}:{dest}:ro"]
    for key, value in (environment or {}).items():
        command += ["-e", f"{key}={value}"]
    return run(command + ["--entrypoint", "/bin/sh", IMAGE, "-c", args], timeout=timeout, check=check)


def install(case):
    deps = CACHE / case / "deps"
    ready = deps / ".ready"
    if not ready.is_file():
        deps.mkdir(parents=True, exist_ok=True)
        import shlex
        command = "uv pip install --link-mode copy --python /usr/local/bin/python --no-index --find-links /wheels --target /deps " + shlex.join(CASES[case][5])
        docker(command, writable=[(deps, "/deps")], readonly=[(ASSETS / "wheels", "/wheels")], timeout=160)
        ready.touch()
    return deps


def grade(case, repo, *, hidden, smoke=False):
    import shlex
    targets = ["/tests/test_state.py"] if hidden else CASES[case][6]
    pythonpath = "/deps:/app"
    env = dict(PYTHONPATH=pythonpath, PYTHONDONTWRITEBYTECODE="1", PIP_NO_INDEX="1", PIP_FIND_LINKS="/wheels",
               PIP_DISABLE_PIP_VERSION_CHECK="1", PYTEST_ADDOPTS="-o addopts=", GIT_CONFIG_COUNT="1",
               GIT_CONFIG_KEY_0="safe.directory", GIT_CONFIG_VALUE_0="/app")
    mounts = [(install(case), "/deps"), (ASSETS / "wheels", "/wheels")]
    if hidden:
        mounts += [(task_dir(case) / "tests", "/tests")]
    # Run the published verifier body after offline bootstrapping its packages.
    test_command = (f"python -m compileall -q {CASES[case][1]}" if smoke
                    else "python -m pytest -q --tb=short " + shlex.join(targets))
    if smoke and case == "telegram":
        probe = (
            "import inspect, warnings; "
            "from telegram.request import HTTPXRequest; "
            "warnings.filterwarnings('error', message='.*proxies.*deprecated.*', category=DeprecationWarning); "
            "name = 'proxy' if 'proxy' in inspect.signature(HTTPXRequest).parameters else 'proxy_url'; "
            "HTTPXRequest(**{name: 'http://example.invalid:8080'})"
        )
        test_command = "python -c " + shlex.quote(probe)
    return docker("export PATH=/deps/bin:$PATH; cd /app && " + test_command,
                  writable=[(repo, "/app")], readonly=mounts, environment=env, timeout=140, check=False)


def preflight(case):
    base = seed(case)
    install(case)
    dest = CACHE / case / "preflight.json"
    with tempfile.TemporaryDirectory(prefix=f"lu-dep-{case}-") as directory:
        repo = Path(directory) / "repo"
        shutil.copytree(base, repo)
        manifest = (task_dir(case) / "environment" / "patches" / "manifest.patch").read_bytes()
        git(repo, "apply", "--recount", "-", data=manifest)
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "B dependency upgrade")
        control = grade(case, repo, hidden=True)
        git(repo, "reset", "--hard", "HEAD")
        git(repo, "clean", "-fd")
        oracle = (task_dir(case) / "solution" / "code.patch").read_bytes()
        git(repo, "apply", "--recount", "-", data=oracle)
        fixed = grade(case, repo, hidden=True)
        git(repo, "reset", "--hard", "HEAD")
        git(repo, "clean", "-fd")
        git(repo, "apply", "--recount", "-", data=oracle)
        visible = grade(case, repo, hidden=False)
        row = dict(case=case, control=control.returncode, oracle=fixed.returncode,
                   public_oracle=visible.returncode, valid=control.returncode==1 and fixed.returncode==0)
        for summary, result in (("control", control), ("oracle", fixed)):
            (dest.parent / f"preflight-{summary}.log").write_bytes(result.stdout)
        dest.write_text(json.dumps(row), encoding="utf-8")
        print(json.dumps(row), flush=True)
        if not row["valid"]:
            print(fixed.stdout.decode(errors="replace")[-3000:], flush=True)
            return 1
    return 0


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("case", choices=CASES)
    args = parser.parse_args()
    raise SystemExit(preflight(args.case))
