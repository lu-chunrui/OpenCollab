"""Evaluate a scripted B publication during real OpenCollab workflow runs."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlsplit


PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from opencollab import OpenCollab

from experiment_archive import Batch, redact
from live_dependency import live_dependency
from live_dependency_cases import LIVE_10, LIVE_50, LIVE_CASES, PILOT
import run_main
from three_file import A_V2, C_TASK, RULES, check, draft_probe_failures, draft_probe_inputs


METHOD = "live-dependency"
RENAME_PILOT = ("rename", "rename-discount", "rename-premium")
REPAIR_PILOT = ("checkpoint-holdout-negative-tail", "checkpoint-holdout-two-helpers", "checkpoint-holdout-window",
                "dual-dependency-both-changed", "dual-dependency-uplift", "edge-behavior-minus-two",
                "edge-behavior-upper-limit", "rename-discount", "rename-premium")
DATASET = LIVE_10
DATASETS = {"10": LIVE_10, "50": LIVE_50}
ARMS = ("Single2", "Duo", "Team", METHOD)
TIMEOUT = 180
OLD_B = "from a import bump\n\ndef produce_b(value):\n    return bump(value)\n"


def client_settings(framework):
    values = {}
    config_file = Path(os.environ.get("OPENCOLLAB_CONFIG_FILE", PROJECT / "config/.env"))
    for line in config_file.read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    url = values["OPENCOLLAB_BASE_URL"]
    authority = urlsplit(url)
    if authority.scheme != "https" or authority.netloc != "api.deepseek.com":
        raise ValueError("Expected the configured HTTPS DeepSeek endpoint")
    os.environ["NO_PROXY"] = "api.deepseek.com"
    return dict(model="deepseek-flash", provider=values["OPENCOLLAB_PROVIDER"], api_key=values["OPENCOLLAB_API_KEY"],
                base_url=url, config=dict(thinking=False, temperature=0.2, llm_max_retries=1, llm_timeout=45))


def init(root):
    root.mkdir()
    run_main.git(root, "init", "-q")
    run_main.git(root, "config", "user.name", "Experiment")
    run_main.git(root, "config", "user.email", "experiment@example.invalid")
    run_main.git(root, "config", "commit.gpgsign", "false")
    files = {
        "a.py": A_V2, "b.py": OLD_B, "c.py": "",
        ".gitignore": ".live-dependency/\n__pycache__/\n.pytest_cache/\n",
        "test_public.py": "from c import produce_c\nassert produce_c(0) == 10\n",
    }
    for name, source in files.items():
        (root / name).write_text(source, encoding="utf-8")
    shutil.copyfile(Path(__file__).with_name("register_upstream.py"), root / "register_upstream.py")
    run_main.git(root, "add", ".")
    run_main.git(root, "commit", "-qm", "Before B publishes; C has not submitted any code")


def score_c(latest, source, probes):
    numeric = check(latest, source, "c", 10)
    return numeric, numeric["passed"] and not draft_probe_failures(latest, source, probes, require_helper_result=True)


async def run_native(framework, work, request):
    here = Path(__file__).resolve().parent
    cmd = run_main.namespace(framework, work, here / "official_worker.py")
    extra = {"live_native_worker.py": here / "live_native_worker.py"}
    extra.update({name: PROJECT / name for name in ("live_dependency.py", "three_file.py", "workflow.py",
                                                  "cases.py", "three_file_cases.py")})
    mounts = [part for name, source in extra.items() for part in ("--ro-bind", str(source), f"/tools/{name}")]
    delimiter = cmd.index("--")
    cmd[delimiter:delimiter] = mounts
    cmd[-1] = "/tools/live_native_worker.py"
    proc = await asyncio.create_subprocess_exec(*cmd, stdin=-1, stdout=-1, stderr=-1)
    try:
        stdout, stderr = await asyncio.wait_for(proc.communicate(json.dumps(request).encode()), 250)
    except TimeoutError:
        proc.kill()
        await proc.communicate()
        raise RuntimeError("Native workflow process exceeded the deadline") from None
    log = redact((stdout + stderr).decode(errors="replace"), request["client"]["api_key"])
    path = work / "result.json"
    if proc.returncode or not path.is_file():
        raise RuntimeError(f"Native workflow failed ({proc.returncode}): {log[-2400:]}")
    return json.loads(path.read_text(encoding="utf-8")), log


async def run_one(name, arm, config, archive, framework, budget):
    case = LIVE_CASES[name]
    with archive.attempt(name, arm, secret=config["api_key"]) as attempt, tempfile.TemporaryDirectory(prefix="oc-live-dep-") as temp:
        work, latest = Path(temp), case.v3 or A_V2
        root = work / "task"
        trace = work / "trace"
        init(root)
        attempt.base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
        print("START", name, arm, flush=True)
        with attempt.git_workspace(root, trace, allowed={"a.py", "b.py", "c.py"}):
            if arm == METHOD:
                start = time.monotonic()
                client = OpenCollab(root, **config)
                result = await client.workflow(live_dependency, {
                    "workspace": str(root), "old_a": A_V2, "new_a": latest, "new_b": case.b,
                    "starting_intent": case.c_draft_task, "rename_pairs": case.rename_pairs,
                }, limit_mode="explicit", budget=budget, timeout=TIMEOUT, artifacts=str(trace))
                output = result.output or {}
                if output.get("code"):
                    (root / "c.py").write_text(output["code"], encoding="utf-8")
                info = dict(status=str(result.status), reason=str(result.reason), tokens=result.tokens,
                            elapsed_s=round(time.monotonic() - start, 3), events=output.get("events", []),
                            timing_matched=bool(output.get("registered")), notified=output.get("notified"),
                            changed_functions=output.get("changed_functions"), renamed_functions=output.get("renamed_functions"),
                            b_function_changes=output.get("b_function_changes"), c_function_changes=output.get("c_function_changes"),
                            verification=output.get("verification"), failures=result.agent_failures)
            else:
                registration = ("请先阅读旧版 a.py 并决定会用到的函数，在写完 c.py 前用 Bash 运行 "
                                "python3 register_upstream.py <函数名列表> 来标记写作中的检查点。"
                                "该工具返回后可以重新读取 a.py 或查看 Git 的上游改动，再继续完成 c.py。")
                if arm == "Team":
                    registration = "C 角色在写完前使用角色配置规定的 register_upstream.py 命令标记检查点。"
                goal = (f"{C_TASK} {RULES}\n{case.c_draft_task}\n"
                        "B 会在你写作期间提交共享助手的新版本。只交付 c.py，保留 B 提交的 a.py 和 b.py。"
                        f"{registration}\n公开测试：python3 -B test_public.py。")
                info, log = await run_native(framework, work, dict(client=config, arm=arm, goal=goal,
                                                                   budget=budget, timeout=TIMEOUT, new_a=latest, new_b=case.b))
                (attempt.raw / "runtime.log").write_text(log, encoding="utf-8")
            source_path = root / "c.py"
            source = source_path.read_text(encoding="utf-8") if source_path.is_file() and not source_path.is_symlink() else ""
            preserved = all((root / file).is_file() and not (root / file).is_symlink()
                            and (root / file).read_text(encoding="utf-8") == text
                            for file, text in (("a.py", latest), ("b.py", case.b)))
            probes = draft_probe_inputs(A_V2, latest)
            score, strict = score_c(latest, source, probes)
            verification = info.get("verification")
            if verification:
                initial_code = verification["initial_code"]
                initial_strict = strict if initial_code == source else score_c(latest, initial_code, probes)[1]
                info["initial_passed"] = preserved and initial_strict
            attempt.complete(dict(info, passed=preserved and strict, numeric_passed=preserved and score["passed"],
                                  c_check=score, final_c=source, upstream_preserved=preserved))
            print("END", name, arm, info["status"], info["tokens"], preserved and strict, info["timing_matched"], flush=True)


async def main(args):
    import opencollab
    framework = Path(opencollab.__file__).resolve().parent.parent
    if args.pilot or args.rename_pilot or args.repair_pilot:
        cases = REPAIR_PILOT if args.repair_pilot else RENAME_PILOT if args.rename_pilot else PILOT
        arms = (METHOD,)
        dataset = "repair-pilot" if args.repair_pilot else "rename-pilot" if args.rename_pilot else "pilot"
    else:
        cases, arms = DATASETS[args.dataset], (args.method,) if args.method else ARMS
        if args.baselines_only:
            arms = ARMS[:-1]
        dataset = args.dataset
    jobs = [(case, arm, 1) for case in cases for arm in arms]
    config = None if args.plan_only else client_settings(framework)
    archive = Batch("main_experiment/run_live_dependency.py", jobs,
                    dict(model="deepseek-flash", dataset=dataset,
                         temperature=0.2, budget=args.budget, timeout_s=TIMEOUT, plan_only=args.plan_only,
                         c_notification_revision="file-audit-rename-guidance-in-notice",
                         c_acceptance="committed-upstream-public-check-one-repair",
                         upstream_publisher="scripted B commit during registered C checkpoint"))
    if args.plan_only:
        return 0
    run_main.BWRAP = Path(os.environ.get("BWRAP") or shutil.which("bwrap") or "bwrap").resolve()
    semaphore = asyncio.Semaphore(args.parallel)

    async def one(case, arm):
        async with semaphore:
            return await run_one(case, arm, config, archive, framework, args.budget)

    outcomes = await asyncio.gather(*(one(case, arm) for case, arm, _ in jobs), return_exceptions=True)
    failures = [failure for failure in outcomes if isinstance(failure, BaseException)]
    for failure in failures:
        print(type(failure).__name__, redact(str(failure), config["api_key"])[:1000], flush=True)
    return int(bool(failures))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    subset = parser.add_mutually_exclusive_group()
    subset.add_argument("--pilot", action="store_true")
    subset.add_argument("--rename-pilot", action="store_true")
    subset.add_argument("--repair-pilot", action="store_true")
    parser.add_argument("--dataset", choices=DATASETS, default="10")
    methods = parser.add_mutually_exclusive_group()
    methods.add_argument("--method", choices=ARMS)
    methods.add_argument("--baselines-only", action="store_true")
    parser.add_argument("--plan-only", action="store_true")
    parser.add_argument("--budget", type=int, default=150_000)
    parser.add_argument("--parallel", type=int, default=10)
    options = parser.parse_args()
    if min(options.budget, options.parallel) < 1:
        parser.error("budget and parallel must be positive")
    sys.exit(asyncio.run(main(options)))
