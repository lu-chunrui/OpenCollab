"""Compare the original Team and Dependency Checkpoint on twelve fixed drafts."""

import argparse
import ast
import asyncio
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import run_main

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))
from cases import CASES_BY_ID
from model import settings_file
from three_file import A_V2, C_TASK, CASES, RULES, check
from three_file_cases import SAMPLES

DEFAULT_ARMS = ("original-team", "dependency-checkpoint")
VERIFIED_TEAM_ARMS = ("updated-team", "direct-ablation", "review-ablation")
ARMS = (*DEFAULT_ARMS, *VERIFIED_TEAM_ARMS)
LOCAL_IDS = (
    "no-update", "b-only", "branch-equivalent-negative", "required-keyword",
    "edge-behavior-minus-two", "dual-dependency-uplift",
)
EXTERNAL_IDS = (
    "phone2numeric__rename", "get_text_list__rename", "slugify__signature",
    "get_text_list__signature", "slugify__rettype", "capfirst__rettype",
)
CASE_IDS = LOCAL_IDS + EXTERNAL_IDS
MODEL = "deepseek-flash"
BUDGET = 500_000
TIMEOUT = 180

GRADE_EXTERNAL = """
import ast
import json
from pathlib import Path

helpers, checks = json.load(__import__('sys').stdin)
tree = ast.parse(Path('c.py').read_text(encoding='utf-8'))
imported = {
    alias.asname or alias.name for node in tree.body if isinstance(node, ast.ImportFrom)
    and node.module == 'a' and node.level == 0 for alias in node.names if alias.name in helpers
}
assert any(
    isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in imported
    for node in ast.walk(tree)
), 'c.py must import and call the shared helper'
from c import deliver
for arguments, expected in checks:
    actual = deliver(*arguments)
    assert type(actual) is type(expected) and actual == expected, (arguments, expected, actual)
"""


@dataclass(frozen=True)
class Task:
    name: str
    before: str
    latest: str
    b_before: str
    b_after: str
    draft: str
    reference: str
    task: str
    checks: tuple
    needs_repair: bool
    source_id: str | None = None
    helper: str = ""
    helpers: tuple = ()

    @property
    def public_test(self):
        entry = "deliver" if self.source_id else "produce_c"
        arguments, expected = self.checks[0]
        return (
            f"from c import {entry}\n\nif __name__ == '__main__':\n"
            f"    actual = {entry}(*{arguments!r})\n"
            f"    assert type(actual) is type({expected!r}) and actual == {expected!r}\n"
        )


def source_digest(source):
    return hashlib.sha256(source.encode("utf-8")).hexdigest()


def make_task(name):
    if name in LOCAL_IDS:
        case = CASES[name]
        checks = tuple(((value,), value + 10) for value in (0, *(item for item in SAMPLES if item != 0)))
        return Task(
            name, A_V2, case.v3 or A_V2, case.b, case.b, case.c_draft, case.c,
            f"{C_TASK}\n{RULES}", checks, case.breaks_draft,
        )

    case = CASES_BY_ID[name]
    helper = case.helper
    original = next(node for node in ast.parse(case.before).body
                    if isinstance(node, ast.FunctionDef) and node.name == helper.target)
    parameters = ", ".join(arg.arg for arg in original.args.args)

    def b_source(plan):
        suffix = ", strict=True" if plan.strict else ""
        value = f"{plan.function}({parameters}{suffix})"
        if plan.unwrap:
            value += "['value']"
        return f"from a import {plan.function}\n\n\ndef produce_b({parameters}):\n    return {value}\n"

    def c_source(plan):
        return f"from a import {plan.function}\n\n\n{helper.caller(plan)}"

    assert case.source_id == name and case.requires_revision
    prompt = (
        f"{helper.task}\nc.py 的入口函数是 deliver({helper.parameters})。"
        "使用 from a import 直接导入并调用已有共享助手，保留原下游功能。"
    )
    return Task(
        name, case.before, case.after, b_source(helper.baseline), b_source(case.expected),
        c_source(helper.baseline), c_source(case.expected), prompt, helper.checks,
        True, case.source_id, helper.target, tuple(sorted({helper.target, case.expected.function})),
    )


def check_c(task, a, c):
    if not task.source_id:
        return check(a, c, "c", 10)
    with tempfile.TemporaryDirectory(prefix="oc-compare-grade-") as directory:
        target = Path(directory)
        (target / "a.py").write_text(a, encoding="utf-8")
        (target / "c.py").write_text(c, encoding="utf-8")
        command = [
            str(run_main.BWRAP), "--unshare-all", "--die-with-parent", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
            "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
            "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
            "--ro-bind", directory, "/task", "--chdir", "/task",
            "--", "/usr/bin/python3", "-B", "-c", GRADE_EXTERNAL,
        ]
        try:
            scored = subprocess.run(
                command, input=json.dumps((task.helpers, task.checks)), text=True,
                capture_output=True, timeout=10, check=False,
            )
        except subprocess.TimeoutExpired:
            return {"passed": False, "error": "Evaluator timed out"}
    return {"passed": scored.returncode == 0, "error": scored.stderr.strip()[-600:]}


def initialize(root, task):
    git = run_main.git
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.name", "Experiment")
    git(root, "config", "user.email", "experiment@example.invalid")
    git(root, "config", "commit.gpgsign", "false")
    for name, source in {
        "a.py": task.before, "b.py": task.b_before, "c.py": task.draft,
        "test_public.py": task.public_test, ".gitignore": "__pycache__/\n.pytest_cache/\n",
    }.items():
        (root / name).write_text(source, encoding="utf-8")
    git(root, "add", ".")
    git(root, "commit", "-qm", "Downstream draft against old upstream")
    (root / "a.py").write_text(task.latest, encoding="utf-8")
    (root / "b.py").write_text(task.b_after, encoding="utf-8")
    git(root, "add", "a.py", "b.py")
    git(root, "commit", "--allow-empty", "-qm", "Release upstream at the draft checkpoint")


def request_for(task, arm, client):
    goal = (
        "上游在 c.py 起草后已经发布更新。c.py 仍是针对上一版 a.py 的草稿。"
        f"检查差异，按需修订 c.py 并交付最终版本。{task.task}\n"
        "保留 a.py、b.py 和测试文件。查看 git diff HEAD~1 HEAD -- a.py b.py 了解上游更新，"
        "运行 python3 -B test_public.py 执行公开示例。"
    )
    request = {"arm": arm, "goal": goal, "budget": BUDGET, "timeout": TIMEOUT, "client": client}
    if arm in VERIFIED_TEAM_ARMS:
        request["team_checks"] = {"function": "deliver" if task.source_id else "produce_c",
                                  "examples": [task.checks[0]]}
    elif arm == "original-team":
        return request
    elif task.source_id:
        inputs = {"before": task.before, "latest": task.latest, "draft": task.draft, "helper": task.helper, "task": task.task}
        request["checkpoint_inputs"] = inputs
    else:
        inputs = {"policy": "draft-impact", "setup": {
            "status": "ready", "files": {"a.v2.py": task.before, "a.py": task.latest,
                                         "b.py": task.b_after, "c.draft.py": task.draft},
            "c_on_v2": {"passed": True}, "c_on_latest": {"passed": not task.needs_repair},
            "b_check": {"passed": True},
        }}
        request["checkpoint_inputs"] = inputs
    return request


def grade(root, task):
    sources = {}
    for name in ("a.py", "b.py", "c.py"):
        path = root / name
        sources[name] = (path.read_text(encoding="utf-8", errors="replace")
                         if path.is_file() and not path.is_symlink() and path.stat().st_size < 100_000 else "")
    protected = sources["a.py"] == task.latest and sources["b.py"] == task.b_after
    verdict = check_c(task, task.latest, sources["c.py"])
    return {"passed": protected and verdict["passed"], "protected": protected, "c_check": verdict,
                "changed": sources["c.py"] != task.draft, "final_c": sources["c.py"]}


async def run_one(arm, task, repeat, args, client, semaphore):
    async with semaphore:
        destination = args.out / arm / f"{repeat:02d}" / task.name
        record_path = destination / "record.json"
        if record_path.exists():
            return
        destination.mkdir(parents=True, exist_ok=True)
        record = {"arm": arm, "case": task.name, "repeat": repeat, "source_id": task.source_id,
                      "needs_repair": task.needs_repair, "model": MODEL, "budget": BUDGET,
                      "draft_sha256": source_digest(task.draft), "latest_sha256": source_digest(task.latest)}
        print("START", arm, task.name, repeat, flush=True)
        with tempfile.TemporaryDirectory(prefix="oc-compare-live-") as directory:
            work = Path(directory)
            root = work / "task"
            initialize(root, task)
            framework = args.baseline if arm == "original-team" else args.framework
            command = run_main.namespace(framework, work, Path(__file__).with_name("compare_worker.py"))
            if arm in VERIFIED_TEAM_ARMS:
                index = command.index("--")
                delivery = Path(__file__).with_name("official_worker.py")
                command[index:index] = ["--ro-bind", str(delivery), "/tools/verified_delivery.py"]
            for file in ("three_file.py", "three_file_cases.py", "workflow.py", "cases.py"):
                command[command.index("--"):command.index("--")] = ["--ro-bind", str(PROJECT / file), f"/project/{file}"]
            process = await asyncio.create_subprocess_exec(*command, stdin=-1, stdout=-1, stderr=-1)
            body = json.dumps(request_for(task, arm, client)).encode()
            try:
                stdout, stderr = await asyncio.wait_for(process.communicate(body), TIMEOUT + 70)
            except TimeoutError:
                process.kill()
                stdout, stderr = await process.communicate()
            log = (stdout + stderr).decode(errors="replace").replace(client["api_key"], "[redacted]")
            (destination / "runtime.log").write_text(log, encoding="utf-8")
            result = work / "result.json"
            if result.is_file() and process.returncode == 0:
                record.update(json.loads(result.read_text(encoding="utf-8")))
            else:
                record.update(status="runner_error", tokens=None, elapsed_s=None,
                              reason=f"Worker exited {process.returncode}; see runtime.log")
            record.update(grade(root, task))
            if record.get("first_candidate"):
                record["first_candidate"]["c_check"] = check_c(task, task.latest, record["first_candidate"]["c"])
            trace = work / "trace"
            if trace.is_dir():
                shutil.copytree(trace, destination / "trace", dirs_exist_ok=True)
            run_main.write_json(record_path, record)
        print("END", arm, task.name, repeat, record["status"], record["passed"], record["tokens"], flush=True)


def preflight(tasks):
    for task in tasks:
        old = check_c(task, task.before, task.draft)
        latest = check_c(task, task.latest, task.draft)
        reference = check_c(task, task.latest, task.reference)
        assert old["passed"] and reference["passed"] and latest["passed"] != task.needs_repair, (
            task.name, old, latest, reference,
        )
        print("PREFLIGHT", task.name, "broken" if task.needs_repair else "valid", flush=True)


def client_config():
    values = settings_file()
    endpoint = urlsplit(values["OPENCOLLAB_BASE_URL"])
    if (endpoint.scheme, endpoint.hostname) != ("https", "api.deepseek.com"):
        raise ValueError("Expected the experiment's configured DeepSeek HTTPS endpoint")
    return {"model": MODEL, "provider": values["OPENCOLLAB_PROVIDER"], "api_key": values["OPENCOLLAB_API_KEY"],
                "base_url": values["OPENCOLLAB_BASE_URL"],
                "config": {"thinking": False, "temperature": 0.2, "llm_max_retries": 1, "llm_timeout": 45}}


async def run(args, tasks):
    client = client_config()
    semaphore = asyncio.Semaphore(args.parallel)
    jobs = []
    for repeat in args.repeats:
        for task in tasks:
            for arm in args.arms if repeat % 2 else reversed(args.arms):
                jobs.append(run_one(arm, task, repeat, args, client, semaphore))
    results = await asyncio.gather(*jobs, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            print("HARNESS ERROR", type(result).__name__, str(result), flush=True)
    return int(any(isinstance(result, BaseException) for result in results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--framework", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--parallel", type=int, default=6)
    parser.add_argument("--arms", nargs="+", choices=ARMS, default=DEFAULT_ARMS)
    parser.add_argument("--repeats", type=int, nargs="+", choices=(1, 2, 3), default=(1, 2, 3))
    parser.add_argument("--cases", nargs="+", choices=CASE_IDS, default=CASE_IDS)
    parser.add_argument("--preflight-only", action="store_true")
    args = parser.parse_args()
    run_main.BWRAP = Path(os.environ["BWRAP"]).resolve(strict=True)
    tasks = [make_task(name) for name in args.cases]
    preflight(tasks)
    return 0 if args.preflight_only else asyncio.run(run(args, tasks))


if __name__ == "__main__":
    raise SystemExit(main())
