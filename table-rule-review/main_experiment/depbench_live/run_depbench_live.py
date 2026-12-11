"""Run the same in-flight manifest upgrade in four OpenCollab workflows."""

import argparse
import ast
import asyncio
from difflib import unified_diff
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from zipfile import ZipFile

from prepare import ASSETS, CACHE, CASES, base_dir, git, grade, task_dir


PROJECT = Path(os.environ.get("LU_EXPERIMENT_ROOT", Path(__file__).resolve().parents[2])).resolve()
sys.path[:0] = [str(PROJECT), str(PROJECT / "main_experiment")]
from experiment_archive import Batch, redact
import run_main
from run_live_dependency import client_settings


ARMS = ("Single2", "Duo", "Team", "live-dependency")
TIMEOUT = 180
BUDGET = 150_000


def definitions(wheel, library):
    def collect(nodes, prefix):
        for node in nodes:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                yield f"{prefix}.{node.name}", ast.unparse(node)
            elif isinstance(node, ast.ClassDef):
                yield from collect(node.body, f"{prefix}.{node.name}")

    with ZipFile(wheel) as archive:
        result = {}
        for path in sorted(archive.namelist()):
            if path.startswith(library + "/") and path.endswith(".py"):
                name = path[:-3].removesuffix("/__init__").replace("/", ".")
                result.update(collect(ast.parse(archive.read(path)).body, name))
    return result


def changed_api(case):
    library, old, new = CASES[case][2:5]
    def wheel(version):
        return next(iter(sorted((ASSETS / "wheels").glob(f"{library}-{version}-*.whl"))))
    previous, latest = definitions(wheel(old), library), definitions(wheel(new), library)
    files = {}
    for name in sorted(previous.keys() | latest.keys()):
        before, after = previous.get(name, ""), latest.get(name, "")
        if before != after:
            diff = "\n".join(unified_diff(before.splitlines(), after.splitlines(), f"v{old}", f"v{new}", lineterm=""))
            files[name] = diff[:1800]
    return files


def manifest(case):
    patch = (task_dir(case) / "environment/patches/manifest.patch").read_text(encoding="utf-8")
    root = base_dir(case)
    names = [line.split("\t")[-1] for line in git(root, "apply", "--numstat", "-", data=patch.encode()).decode().splitlines()]
    with tempfile.TemporaryDirectory(prefix="dep-manifest-") as directory:
        temp = Path(directory) / "repo"
        shutil.copytree(root, temp)
        git(temp, "apply", "--recount", "-", data=patch.encode())
        after = {name: (temp / name).read_text(encoding="utf-8") for name in names}
    return patch, after


async def generate(work, framework, request, phase, log):
    scripts = {"depbench_worker.py": Path(__file__).with_name("depbench_worker.py"),
               "live_native_worker.py": PROJECT / "main_experiment/live_native_worker.py"}
    scripts.update({key: PROJECT / key for key in ("live_dependency.py", "three_file.py", "workflow.py", "cases.py", "three_file_cases.py")})
    command = run_main.namespace(framework, work, PROJECT / "main_experiment/official_worker.py")
    index = command.index("--")
    command[index:index] = [item for name, source in scripts.items() for item in ("--ro-bind", str(source), f"/tools/{name}")]
    command[-1] = "/tools/depbench_worker.py"
    request = dict(request, output_path=f"/run/{phase}.json", artifacts=f"/run/trace/{phase}")
    proc = await asyncio.create_subprocess_exec(*command, stdin=-1, stdout=-1, stderr=-1)
    try:
        out, err = await asyncio.wait_for(proc.communicate(json.dumps(request).encode()), request["timeout"] + 45)
    except TimeoutError:
        proc.kill()
        await proc.communicate()
        raise RuntimeError(f"{phase} process exceeded its deadline") from None
    log.write_text(redact((out + err).decode(errors="replace"), request["client"]["api_key"]), encoding="utf-8")
    if proc.returncode or not (work / f"{phase}.json").exists():
        raise RuntimeError(f"{phase} worker failed ({proc.returncode}): {log.read_text(encoding='utf-8')[-1500:]}")
    return json.loads((work / f"{phase}.json").read_text(encoding="utf-8"))


def validate(case, workspace, start, b_patch, pinned, phase, raw, public_oracle):
    source = CASES[case][1] + "/"
    git(workspace, "add", "-A")
    paths = git(workspace, "diff", "--cached", "--name-only", "-z", start, "--").decode().strip("\0").split("\0")
    unexpected = [path for path in paths if path and not path.startswith(source) and path not in pinned]
    kept_upgrade = all((workspace / path).is_file() and not (workspace / path).is_symlink()
                       and (workspace / path).read_text(encoding="utf-8") == content for path, content in pinned.items())
    patch = git(workspace, "diff", "--cached", "--binary", start, "--", source)
    (raw / f"{phase}-application.diff").write_bytes(patch)
    with tempfile.TemporaryDirectory(prefix="depbench-grade-") as directory:
        repo = Path(directory) / "repo"
        shutil.copytree(base_dir(case), repo)
        git(repo, "apply", "--recount", "-", data=b_patch.encode())
        if patch:
            git(repo, "apply", "--recount", "-", data=patch)
        public = grade(case, repo, hidden=False, smoke=not public_oracle) if phase == "draft" else None
        hidden = grade(case, repo, hidden=True)
    if public is not None:
        (raw / "public-draft.log").write_bytes(public.stdout)
    (raw / f"{phase}-hidden.log").write_bytes(hidden.stdout)
    feedback = []
    if unexpected:
        feedback.append(f"修改了范围外的文件 {unexpected}。请仅保留 {source} 下的修复。")
    if not kept_upgrade:
        feedback.append("交付目录中的依赖清单没有保留 B 的升级。请恢复 B 提交的依赖版本。")
    if public is not None and public.returncode:
        feedback.append(public.stdout.decode(errors="replace")[-2600:])
    return dict(passed=hidden.returncode == 0 and not unexpected and kept_upgrade, hidden_exit=hidden.returncode,
                feedback=feedback, upstream_preserved=kept_upgrade, outside_scope=unexpected)


async def one(case, arm, fixture, config, archive, framework, team_seat_budget):
    preflight, b_patch, b_files, api = fixture
    task_id, source, library, old, new, _, _ = CASES[case]
    with archive.attempt(task_id, arm, secret=config["api_key"]) as saved, tempfile.TemporaryDirectory(prefix="depbench-agent-") as directory:
        work = Path(directory)
        repo = work / "task"
        shutil.copytree(base_dir(case), repo)
        with (repo / ".gitignore").open("a", encoding="utf-8") as stream:
            stream.write("\n.live-dependency/\n__pycache__/\n")
        shutil.copy2(PROJECT / "main_experiment/register_upstream.py", repo / "register_upstream.py")
        git(repo, "add", ".")
        git(repo, "commit", "-qm", "Add local experiment checkpoint")
        saved.base = git(repo, "rev-parse", "HEAD").decode().strip()
        prompt = (f"修复这份真实 Python 仓库对 {library} 的兼容性。B 会在登记检查点时从 {old} 升到 {new}。"
                  f"只提交 {source}/ 里的源码修改，保持项目既有行为。不要编辑测试、依赖清单或检查点脚本。"
                  "不要访问上游仓库、PR 或官方解答。可读本地源码和测试。验收在外部隔离环境执行。")
        if case == "iceberg":
            prompt += ("先在当前工作区搜索 pydantic 的导入和直接调用，写下要保留的调用行为后马上登记，"
                       "然后继续改源码。环境依赖由验收器负责，无需自行安装。")
        request = dict(client=config, budget=BUDGET, timeout=TIMEOUT, arm=arm, goal=prompt, source=source,
                       team_seat_budget=team_seat_budget,
                       manifest_patch=b_patch, manifest_after=b_files, api=api)
        print("START", case, arm, flush=True)
        with saved.git_workspace(repo, work / "trace", allowed=None):
            initial = await generate(work, framework, request, "draft", saved.raw / "draft-runtime.log")
            first = await asyncio.to_thread(validate, case, repo, saved.base, b_patch, b_files, "draft", saved.raw,
                                            preflight.get("public_oracle") == 0)
            final, repair = first, None
            role = {"Team": "team-coder-repair", "Single2": "single2-c-repair", "live-dependency": "live-c-repair"}.get(arm)
            if arm == "Duo" and isinstance(initial["output"], dict):
                candidate = initial["output"].get("adopted") or initial["output"].get("winner")
                if candidate in ("A", "B"):
                    role = f"duo-candidate-{candidate.lower()}-repair"
            remaining = BUDGET - initial["tokens"]
            time_left = TIMEOUT - initial["seconds"]
            if first["feedback"] and role and remaining > 0 and time_left > 0:
                next_prompt = (f"{prompt}\n你是原流程里负责源码的角色 {role}。"
                               "B 已提交升级。只进行一次修订，读当前补丁并修复下面公开验收看到的问题。\n"
                               + "\n".join(first["feedback"]))
                followup = dict(request, repair=True, role=role, goal=next_prompt, budget=remaining, timeout=time_left)
                repair = await generate(work, framework, followup, "repair", saved.raw / "repair-runtime.log")
                final = await asyncio.to_thread(validate, case, repo, saved.base, b_patch, b_files, "final", saved.raw, False)
            actors = {event["actor"] for event in initial["events"] if event["event"] == "b_published"}
            required = {"Single2": {"single"}, "Duo": {"dual-coder-contract-a", "dual-coder-contract-b"},
                        "Team": {"coder"}, "live-dependency": {"live-c"}}[arm]
            saved.complete(dict(status=initial["status"], reason=initial["reason"], initial_tokens=initial["tokens"],
                                team_seat_budget=team_seat_budget if arm == "Team" else None,
                                repair_tokens=repair["tokens"] if repair else 0,
                                tokens=initial["tokens"] + (repair["tokens"] if repair else 0),
                                initial_passed=first["passed"], passed=final["passed"], verification=first, final=final,
                                timing_matched=required <= actors, events=initial["events"], repair=repair,
                                source_edits_at_publish=sum(bool(e["source_edited_before"]) for e in initial["events"]
                                                            if e["event"] == "manifest_committed")))
            print("END", case, arm, int(first["passed"]), int(final["passed"]), initial["tokens"],
                  repair["tokens"] if repair else 0, required <= actors, flush=True)


async def main(args):
    import opencollab
    framework = Path(opencollab.__file__).resolve().parent.parent
    config = client_settings(framework)
    run_main.BWRAP = Path(os.environ["BWRAP"])
    fixtures = {}
    for case in args.cases:
        preflight = json.loads((CACHE / case / "preflight.json").read_text(encoding="utf-8"))
        if not preflight["valid"]:
            raise ValueError(f"{case} did not pass offline oracle validation")
        fixtures[case] = (preflight, *manifest(case), changed_api(case))
    arms = args.arms or ARMS
    jobs = [(CASES[case][0], arm, 1) for case in args.cases for arm in arms]
    archive = Batch("main_experiment/depbench_live/run_depbench_live.py", jobs,
                    dict(dataset="DepBench 3eef955", budget=BUDGET, timeout_s=TIMEOUT, cases=list(args.cases),
                         model=config["model"], python_image="lu:baseline", c_acceptance="public-only one repair",
                         team_seat_budget=args.team_seat_budget,
                         preflight={case: fixture[0] for case, fixture in fixtures.items()}))
    semaphore = asyncio.Semaphore(args.parallel)

    async def wrapped(case, arm):
        async with semaphore:
            return await one(case, arm, fixtures[case], config, archive, framework, args.team_seat_budget)

    results = await asyncio.gather(*(wrapped(case, arm) for case in args.cases for arm in arms), return_exceptions=True)
    for error in results:
        if isinstance(error, BaseException):
            print(type(error).__name__, redact(str(error), config["api_key"])[:1200], flush=True)
    return int(any(isinstance(error, BaseException) for error in results))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("cases", nargs="+", choices=CASES)
    parser.add_argument("--arms", nargs="+", choices=ARMS)
    parser.add_argument("--team-seat-budget", choices=("equal", "shared"), default="shared")
    parser.add_argument("--parallel", type=int, default=6)
    sys.exit(asyncio.run(main(parser.parse_args())))
