"""Measure Team inbox delivery with four paired MBPP+ conditions."""

import argparse
import ast
import asyncio
import copy
import gzip
import json
import os
import shutil
import subprocess
import sys
import tempfile
from hashlib import sha256
from pathlib import Path

ROOT = Path(os.environ["LU_EXPERIMENT_ROOT"]).resolve()
sys.path[:0] = [str(ROOT), str(ROOT / "main_experiment")]
import run_main
from experiment_archive import Batch, redact
from run_live_dependency import client_settings

IDS = (11, 12, 17, 69, 95, 108)
CONTRACTS = {
    11: "The character is a single character. Remove it just once if it occurs only once.",
    12: "Sort rows by their sum and preserve the order of rows whose sums are equal.",
    17: "The side length may be an integer or a float.",
    69: "A sublist must be contiguous. An empty sublist occurs in every list.",
    95: "The outer list is nonempty. Its individual lists can be empty.",
    108: "Keep duplicates.",
}
ARMS = ("Equal-before", "Equal-after", "Shared-before", "Shared-after")
BASE = "500ea571b5ebce3ea52576735dee146bb547d9f2"
BUDGET = 150_000
SOURCE_SHA = "af43697e8791c4c149bdfd6b489d8b5412507551ac20e28a439f650b8225db63"
PUBLISH_CHECK = """
import json
from runpy import run_path
import sys

entry, checks = json.load(sys.stdin)
try:
    f = run_path('/case/solution.py')[entry]
except Exception as error:
    print(json.dumps({'checked': 0, 'failure': str(error)}))
    raise SystemExit
for count, (args, expected) in enumerate(checks, 1):
    try:
        actual = f(*args)
        if actual != expected:
            raise ValueError(f'expected {expected!r}, got {actual!r}')
    except Exception as error:
        print(json.dumps({'checked': count, 'failure': str(error)[:500]}))
        break
else:
    print(json.dumps({'checked': len(checks), 'failure': None}))
"""


def git(root, *args):
    return subprocess.check_output(
        ["git", "-c", f"safe.directory={root}", "-C", str(root), *args],
        stderr=subprocess.PIPE,
        timeout=30,
    )


def read_cases(dataset):
    assert sha256(dataset.read_bytes()).hexdigest() == SOURCE_SHA
    wanted = {f"Mbpp/{number}" for number in IDS}
    with gzip.open(dataset, "rt", encoding="utf-8") as file:
        rows = {
            row["task_id"]: row
            for line in file
            if (row := json.loads(line))["task_id"] in wanted
        }
    assert rows.keys() == wanted
    for key, row in rows.items():
        entry = row["entry_point"]
        source = row["canonical_solution"]
        definitions = ast.parse(source).body
        function = next(
            node
            for node in definitions
            if isinstance(node, ast.FunctionDef) and node.name == entry
        )
        signature = ast.unparse(function.args)
        scope = {}
        exec(compile(source, key, "exec"), scope)  # noqa: S102 -- Reference code comes from the pinned release.
        calls = row["base_input"] + row["plus_input"]
        reference = [(args, scope[entry](*copy.deepcopy(args))) for args in calls]
        row.update(
            signature=signature,
            checks=reference,
            public=reference[: len(row["base_input"])],
            contract_text=CONTRACTS[int(key.split("/")[-1])],
        )
    return rows


def grade(root, task):
    command = [
        str(run_main.BWRAP),
        "--unshare-all",
        "--die-with-parent",
        "--clearenv",
        "--ro-bind",
        "/usr",
        "/usr",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--setenv",
        "LC_ALL",
        "C.UTF-8",
        "--tmpfs",
        "/tmp",
        "--ro-bind",
        str(root),
        "/case",
        "--chdir",
        "/case",
        "--",
        "/usr/bin/python3",
        "-B",
        "-c",
        PUBLISH_CHECK,
    ]
    try:
        result = subprocess.run(
            command,
            input=json.dumps([task["entry_point"], task["checks"]]).encode(),
            capture_output=True,
            timeout=20,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return {"passed": False, "checked": None, "failure": "Local scoring timed out"}
    try:
        report = json.loads(result.stdout.splitlines()[-1])
    except (IndexError, ValueError):
        if result.returncode != 0 and result.stderr.startswith(b"bwrap:"):
            raise RuntimeError(result.stderr.decode(errors="replace"))
        return {
            "passed": False,
            "checked": None,
            "failure": "Scoring did not produce a report",
        }
    return dict(
        report,
        passed=result.returncode == 0
        and report["failure"] is None
        and report["checked"] == len(task["checks"]),
    )


def snapshots(directory, framework):
    before, after = [directory / version for version in ("before", "after")]
    for tree in (before, after):
        shutil.copytree(
            framework / "opencollab",
            tree / "opencollab",
            ignore=shutil.ignore_patterns("__pycache__"),
        )
        (tree / "configs").mkdir()
        shutil.copyfile(
            ROOT / "config/team.collab.yaml", tree / "configs/team.collab.yaml"
        )
    base_files = ROOT / "framework-patches/upstream-base/opencollab/application"
    for name in ("scheduler_messaging.py", "scheduler_lifecycle.py"):
        shutil.copyfile(base_files / name, before / "opencollab/application" / name)
    patch_file = ROOT / "framework-patches/prebuilt-team-inbox-batching.patch"
    subprocess.run(["git", "apply", "-p2", str(patch_file)], cwd=after, check=True)
    assert changed_paths(before, after) == {
        "opencollab/application/scheduler_lifecycle.py",
        "opencollab/application/scheduler_messaging.py",
    }
    return {"before": before, "after": after}


def changed_paths(before, after):
    return {
        path.relative_to(before).as_posix()
        for path in before.rglob("*")
        if path.is_file()
        and path.read_bytes() != (after / path.relative_to(before)).read_bytes()
    }


def initialize(root, task):
    root.mkdir()
    entry, signature = task["entry_point"], task["signature"]
    (root / "solution.py").write_text(
        f"def {entry}({signature}):\n    raise NotImplementedError\n", encoding="utf-8"
    )
    public = (
        f"from solution import {entry}\n\nfor args, expected in {task['public']!r}:\n"
    )
    public += f"    actual = {entry}(*args)\n    assert actual == expected, (args, expected, actual)\nprint('PASS')\n"
    (root / "test_public.py").write_text(public, encoding="utf-8")
    (root / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n", encoding="utf-8")
    git(root, "init", "-q")
    git(root, "add", ".")
    git(
        root,
        "-c",
        "user.name=Experiment",
        "-c",
        "user.email=experiment@example.invalid",
        "-c",
        "commit.gpgsign=false",
        "commit",
        "-qm",
        "MBPP+ function stub",
    )
    return git(root, "rev-parse", "HEAD").decode().strip()


async def run_one(case, task, arm, trees, client, batch):
    mode, version = arm.lower().split("-")
    with (
        batch.attempt(case, arm, secret=client["api_key"]) as attempt,
        tempfile.TemporaryDirectory(prefix="mbpp-team-") as tmp,
    ):
        work = Path(tmp)
        root = work / "task"
        attempt.base = initialize(root, task)
        goal = (
            f"Complete solution.py only. {task['prompt']}\n{task['contract_text']}\n"
            "On this team, ask Coder to implement in their worktree and send the candidate commit. "
            "Also ask Tester to verify that candidate once it is available and report the result and commit. "
            "Use python3 -B test_public.py. Deliver the verified solution.py in the Analyst's delivery workspace. "
            "Keep the test and other files unchanged."
        )
        command = run_main.namespace(
            trees[version], work, ROOT / "main_experiment/official_worker.py"
        )
        request = {
            "client": client,
            "arm": "Team",
            "goal": goal,
            "budget": BUDGET,
            "team_seat_budget": mode,
        }
        print("START", case, arm, flush=True)
        with attempt.git_workspace(root, work / "trace", allowed={"solution.py"}):
            process = await asyncio.create_subprocess_exec(
                *command, stdin=-1, stdout=-1, stderr=-1
            )
            try:
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(json.dumps(request).encode()), 235
                )
            except TimeoutError:
                process.kill()
                await process.communicate()
                raise RuntimeError("Team worker exceeded its deadline") from None
            log = redact((stdout + stderr).decode(errors="replace"), client["api_key"])
            (attempt.raw / "runtime.log").write_text(log, encoding="utf-8")
            result = work / "result.json"
            if process.returncode or not result.exists():
                raise RuntimeError(
                    f"Team worker failed ({process.returncode}): {log[-1000:]}"
                )
            row = json.loads(result.read_text(encoding="utf-8"))
            git(root, "add", "-A")
            changed = (
                git(root, "diff", "--cached", "--name-only", "-z", attempt.base)
                .decode()
                .split("\0")
            )
            scope_ok = (
                set(changed) <= {"", "solution.py"}
                and not (root / "solution.py").is_symlink()
            )
            scored = (
                await asyncio.to_thread(grade, root, task)
                if scope_ok
                else {"passed": False, "failure": "Edited other files"}
            )
            attempt.complete(
                dict(
                    row,
                    passed=scored["passed"],
                    scoring=scored,
                    team_seat_budget=mode,
                    inbox_fix=version == "after",
                )
            )
        print(
            "END", case, arm, row["status"], row["tokens"], scored["passed"], flush=True
        )


async def main(args):
    run_main.BWRAP = Path(os.environ["BWRAP"])
    cases = read_cases(args.dataset)
    import opencollab
    framework = Path(opencollab.__file__).resolve().parent.parent
    with tempfile.TemporaryDirectory(prefix="mbpp-framework-") as directory:
        trees = snapshots(Path(directory), framework)
        for name, case in cases.items():
            with tempfile.TemporaryDirectory(prefix="mbpp-control-") as folder:
                root = Path(folder) / "task"
                initialize(root, case)
                assert not grade(root, case)["passed"], name
                (root / "solution.py").write_text(
                    case["canonical_solution"], encoding="utf-8"
                )
                assert grade(root, case)["passed"], name
                print("CONTROL", name, len(case["checks"]), flush=True)
        if args.preflight:
            return 0
        client = client_settings(framework)
        jobs = [
            (name, ARMS[(index + offset) % 4], 1)
            for index, name in enumerate(cases)
            for offset in range(4)
        ]
        batch = Batch(
            "main_experiment/mbpp_team/run_mbpp_team.py",
            jobs,
            {
                "dataset": "MBPP+ v0.2.0, 6 selected tasks",
                "sha256": SOURCE_SHA,
                "budget": BUDGET,
                "model": client["model"],
                "timeout_s": 180,
                "temperature": 0.2,
                "parallel": args.parallel,
                "serialized_turns": True,
                "team_delivery": "analyst",
                "before_base": BASE,
                "experimental_fix_modes": ["equal", "shared"],
            },
        )
        gate = asyncio.Semaphore(args.parallel)

        async def launch(name, arm):
            async with gate:
                await run_one(name, cases[name], arm, trees, client, batch)

        results = await asyncio.gather(
            *(launch(name, arm) for name, arm, _ in jobs), return_exceptions=True
        )
        errors = [result for result in results if isinstance(result, BaseException)]
        for error in errors:
            print(
                type(error).__name__, redact(str(error), client["api_key"]), flush=True
            )
        return int(bool(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("dataset", type=Path)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--parallel", type=int, default=8)
    sys.exit(asyncio.run(main(parser.parse_args())))
