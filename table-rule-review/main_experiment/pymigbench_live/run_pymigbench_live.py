"""Compare the four workflows on verified executable PyMigBench replays."""

import argparse
import ast
import asyncio
from difflib import unified_diff
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

from grade_candidate import check
from migration_cases import CASES


HERE = Path(__file__).resolve().parent
PROJECT = Path(os.environ.get("LU_EXPERIMENT_ROOT", HERE.parents[1])).resolve()
sys.path[:0] = [str(PROJECT), str(PROJECT / "main_experiment"), str(PROJECT / "main_experiment/depbench_live")]
from experiment_archive import Batch, redact
from live_dependency import function_changes
from run_depbench_live import ARMS, BUDGET, TIMEOUT, client_settings, generate, git, run_main


def old_call(case):
    source = ast.parse(case.old_c)
    return next(node.names[0].name for node in source.body if isinstance(node, ast.ImportFrom))


def check_input(case, c, *, before=False, public=False):
    return dict(c=c, a=case.old_a if before else case.new_a, tests=case.tests[:1] if public else case.tests,
                required=old_call(case) if before or not case.affected else case.new_api)


def upstream(case):
    before = {"a.py": case.old_a, "b.py": f"from a import {case.old_api}\n"}
    after = {"a.py": case.new_a, "b.py": f"from a import {case.new_api}\n"}
    blocks = [
        f"diff --git a/{path} b/{path}\n" + "".join(unified_diff(
            before[path].splitlines(True), contents.splitlines(True), f"a/{path}", f"b/{path}"))
        for path, contents in after.items() if before[path] != contents
    ]
    return before, after, "".join(blocks)


def local_preflight():
    assert len(CASES) == 16 and sum(c.affected for c in CASES.values()) == 12
    for name, case in CASES.items():
        results = (check(check_input(case, case.old_c, before=True)), check(check_input(case, case.old_c)),
                   check(check_input(case, case.reference_c)))
        assert not results[0] and bool(results[1]) == case.affected and not results[2], (name, results)
    return {name: dict(source=case.source, affected=case.affected, old=case.old_api, new=case.new_api)
            for name, case in CASES.items()}


def check_publication():
    for name, case in CASES.items():
        before, after, patch = upstream(case)
        with tempfile.TemporaryDirectory(prefix="migbench-preflight-") as directory:
            root = Path(directory)
            git(root, "init", "-q")
            for file, content in before.items():
                (root / file).write_text(content, encoding="utf-8")
            (root / "c.py").write_text(case.old_c, encoding="utf-8")
            git(root, "add", ".")
            git(root, "commit", "-qm", "Fixture baseline")
            base = git(root, "rev-parse", "HEAD").decode().strip()
            git(root, "apply", "--recount", "-", data=patch.encode())
            wrong = validate(case, root, base, after)
            assert wrong["upstream_preserved"] and wrong["passed"] == (not case.affected), (name, wrong)
            (root / "c.py").write_text(case.reference_c, encoding="utf-8")
            correct = validate(case, root, base, after)
            assert correct["passed"], (name, correct)


def validate(case, repo, base, b_files):
    file = repo / "c.py"
    c = file.read_text(encoding="utf-8") if file.is_file() and not file.is_symlink() else ""
    git(repo, "add", "-A")
    names = git(repo, "diff", "--cached", "--name-only", "-z", base).decode().split("\0")
    outside_scope = [name for name in names if name and name not in {"a.py", "b.py", "c.py"}]
    kept_b = all((repo / name).is_file() and not (repo / name).is_symlink()
                 and (repo / name).read_text(encoding="utf-8") == source for name, source in b_files.items())
    command = [str(run_main.BWRAP), "--unshare-all", "--die-with-parent", "--clearenv", "--ro-bind", "/usr", "/usr",
               "--setenv", "LC_ALL", "C.UTF-8",
               "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--dev", "/dev", "--tmpfs", "/tmp",
               "--ro-bind", str(HERE / "grade_candidate.py"), "/check.py", "--", "/usr/bin/python3", "-B", "/check.py"]

    def verify(public):
        data = json.dumps(check_input(case, c, public=public), ensure_ascii=False).encode()
        try:
            result = subprocess.run(command, input=data, capture_output=True, timeout=8, check=True)
        except subprocess.TimeoutExpired:
            return [{"error": "提交未在验收时间内返回。"}]
        return json.loads(result.stdout)

    public = verify(public=True)
    evaluation = verify(public=False)
    return dict(passed=not evaluation and not outside_scope and kept_b, public_failures=public,
                evaluation_failures=evaluation, upstream_preserved=kept_b, outside_scope=outside_scope, code=c)


def repair_role(arm, initial):
    if arm == "Duo":
        output = initial["output"] or {}
        chosen = (output.get("adopted") or output.get("winner")) if isinstance(output, dict) else None
        return f"duo-candidate-{chosen.lower()}-repair" if chosen in ("A", "B") else None
    return {"Single2": "single2-c-repair", "Team": "team-coder-repair", "live-dependency": "live-c-repair"}[arm]


async def one(name, arm, framework, config, archive):
    case = CASES[name]
    with archive.attempt(name, arm, secret=config["api_key"]) as attempt, tempfile.TemporaryDirectory(prefix="migbench-") as temp:
        work = Path(temp)
        root = work / "task"
        root.mkdir()
        git(root, "init", "-q")
        original, newest, b_patch = upstream(case)
        for file, body in (original | {"c.py": case.old_c}).items():
            (root / file).write_text(body, encoding="utf-8")
        (root / ".gitignore").write_text(".live-dependency/\n__pycache__/\n.pytest_cache/\n", encoding="utf-8")
        public = repr(list(case.tests[:1]))
        (root / "test_public.py").write_text("from c import produce_c\n\n" +
            f"for args, expected in {public}:\n    actual = produce_c(*args)\n    assert type(actual) is type(expected) and actual == expected, (args, expected, actual)\n",
            encoding="utf-8")
        shutil.copyfile(PROJECT / "main_experiment/register_upstream.py", root / "register_upstream.py")
        git(root, "add", ".")
        git(root, "commit", "-qm", "Old client and dependency adapter")
        attempt.base = git(root, "rev-parse", "HEAD").decode().strip()
        git(root, "apply", "--check", "--recount", "-", data=b_patch.encode())
        changes = function_changes(case.old_a, case.new_a)
        notice = changes[case.old_api]["diff"]
        if case.renames:
            notice = f"{case.old_api} → {case.new_api}\n{notice}\n{changes[case.new_api]['diff']}"
        api = {case.old_api: notice}
        prompt = (f"{case.goal}\n这是小型依赖迁移复现。B 会更新 a.py 和 b.py。"
                  "只交付 c.py，继续用 a.py 提供的共享函数完成原任务。可运行 python3 -B test_public.py。"
                  "保留其他文件；只从 a 导入所需函数，切换后保留用户可见的返回值和类型。")
        request = dict(client=config, arm=arm, goal=prompt, source="c.py", budget=BUDGET, timeout=TIMEOUT,
                       team_seat_budget="shared", compact_fixture=True, manifest_patch=b_patch,
                       manifest_after=newest, api=api, renames=case.renames)
        print("START", name, arm, flush=True)
        with attempt.git_workspace(root, work / "trace", allowed={"a.py", "b.py", "c.py"}):
            initial = await generate(work, framework, request, "draft", attempt.raw / "draft-runtime.log")
            first = await asyncio.to_thread(validate, case, root, attempt.base, newest)
            first_tokens = initial["tokens"]
            second, final = None, first
            role = repair_role(arm, initial)
            remaining, time_left = BUDGET - first_tokens, TIMEOUT - initial["seconds"]
            if first["public_failures"] and role and remaining > 0 and time_left > 0:
                draft = (f"{prompt}\n你负责原工作流的 c.py，请根据公开验收结果修订一次，用 structured_output 提交完整 c.py。"
                         f"\nB 提交的 a.py：\n{case.new_a}\n你的首稿：\n{first['code']}"
                         f"\n公开验收结果：{json.dumps(first['public_failures'], ensure_ascii=False)}")
                followup = dict(request, goal=draft, role=role, repair=True, budget=remaining, timeout=time_left)
                second = await generate(work, framework, followup, "repair", attempt.raw / "repair-runtime.log")
                final = await asyncio.to_thread(validate, case, root, attempt.base, newest)
            registered = {event["actor"] for event in initial["events"] if event["event"] == "b_published"}
            expected = {"Single2": {"single"}, "Duo": {"dual-coder-contract-a", "dual-coder-contract-b"},
                        "Team": {"coder"}, "live-dependency": {"live-c"}}[arm]
            repair_tokens = second["tokens"] if second else 0
            attempt.complete(dict(status=initial["status"], reason=initial["reason"], initial_passed=first["passed"],
                                  passed=final["passed"], initial_tokens=first_tokens, tokens=first_tokens + repair_tokens,
                                  repair_tokens=repair_tokens, verification=first, final=final, affected=case.affected,
                                  timing_matched=expected <= registered, events=initial["events"], repair=second))
            print("END", name, arm, int(first["passed"]), int(final["passed"]), first_tokens, repair_tokens,
                  expected <= registered, flush=True)


async def main(args):
    dataset = local_preflight()
    run_main.BWRAP = Path(os.environ["BWRAP"])
    check_publication()
    if args.preflight:
        print(json.dumps(dataset, ensure_ascii=False, indent=2))
        return 0
    import opencollab
    framework = Path(opencollab.__file__).resolve().parent.parent
    config = client_settings(framework)
    jobs = [(case, arm, 1) for case in args.cases for arm in ARMS]
    archive = Batch("main_experiment/pymigbench_live/run_pymigbench_live.py", jobs,
                    dict(dataset="PyMigBench v2.2.0 small-workspace replays", team_seat_budget="shared", budget=BUDGET,
                         timeout_s=TIMEOUT, model=config["model"], temperature=0.2,
                         per_case={name: dataset[name] for name in args.cases}))
    semaphore = asyncio.Semaphore(args.parallel)

    async def run(case, arm):
        async with semaphore:
            await one(case, arm, framework, config, archive)

    results = await asyncio.gather(*(run(case, arm) for case, arm, _ in jobs), return_exceptions=True)
    errors = [e for e in results if isinstance(e, BaseException)]
    for error in errors:
        print(type(error).__name__, redact(str(error), config["api_key"])[:1200], flush=True)
    return int(bool(errors))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--cases", nargs="+", choices=CASES, default=list(CASES))
    parser.add_argument("--parallel", type=int, default=16)
    sys.exit(asyncio.run(main(parser.parse_args())))
