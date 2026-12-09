"""Compare Team delivery on SWE-bench Lite or Exercism Python tasks."""

import argparse
import asyncio
import io
import json
import os
import shlex
import shutil
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path, PurePosixPath
from time import perf_counter
from urllib.parse import urlsplit

ARMS = ("original-team", "direct-team")
MODEL = "deepseek-flash"
BUDGET = 500_000
TIMEOUT = 180


def git(root, *args, data=None):
    return subprocess.run(["git", *args], cwd=root, input=data, check=True, capture_output=True, timeout=30).stdout


def source_only(paths, implementation_file=None):
    names = [PurePosixPath(path) for path in paths if path]
    if implementation_file:
        return names == [PurePosixPath(implementation_file)]
    return bool(names) and all(name.parts[0] == "sympy" and "tests" not in name.parts
                               and "testing" not in name.parts and name.suffix == ".py" for name in names)


def box(bwrap):
    return [str(bwrap), "--unshare-all", "--die-with-parent", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64", "--ro-bind", "/etc/alternatives", "/etc/alternatives",
            "--dev", "/dev", "--proc", "/proc"]


def env_options(pythonpath):
    return ["--setenv", "PATH", "/usr/bin:/bin", "--setenv", "PYTHONPATH", pythonpath,
            "--setenv", "HOME", "/tmp", "--setenv", "LC_ALL", "C.UTF-8", "--setenv", "PYTHONDONTWRITEBYTECODE", "1"]


def test_result(bwrap, deps, root, command):
    args = box(bwrap) + ["--tmpfs", "/tmp", "--ro-bind", str(root), "/case", "--chdir", "/case"]
    if deps is not None:
        args += ["--ro-bind", str(deps), "/deps"]
    args += env_options("/deps") + ["--", "/bin/sh", "-c", command]
    try:
        done = subprocess.run(args, capture_output=True, text=True, timeout=55, check=False, errors="replace")
        return {"passed": done.returncode == 0, "returncode": done.returncode, "log": done.stdout + done.stderr}
    except subprocess.TimeoutExpired:
        return {"passed": False, "returncode": None, "log": "The test command exceeded its timeout"}


def test_command(task):
    if task.get("implementation_file"):
        return "python3 -B -m unittest -v public_test"
    return shlex.join(["python3", "-B", "bin/test", "-C", "--verbose", *task["test_files"]])


def guarded_source(root, base, implementation_file=None):
    paths = git(root, "diff", "--name-only", "--no-renames", "-z", base).decode().split("\0")
    if implementation_file and ((root / implementation_file).is_symlink() or not (root / implementation_file).is_file()):
        return False
    return source_only(paths, implementation_file) and not git(root, "ls-files", "--others", "--exclude-standard", "-z")


def initialize(task, root, sources):
    shutil.copytree(sources / task["instance_id"], root)
    (root / "test_public.sh").write_text(f"#!/bin/sh\nexec {test_command(task)}\n", encoding="utf-8")
    git(root, "init", "-q")
    git(root, "config", "user.name", "Experiment")
    git(root, "config", "user.email", "experiment@example.invalid")
    git(root, "config", "commit.gpgsign", "false")
    git(root, "add", ".")
    git(root, "commit", "-qm", "Benchmark source snapshot")
    return git(root, "rev-parse", "HEAD").decode().strip()


def check_candidate(task, args, sources, patch):
    with tempfile.TemporaryDirectory(prefix="oc-team-grade-") as tmp:
        target = Path(tmp) / "source"
        shutil.copytree(sources / task["instance_id"], target)
        try:
            if patch:
                git(target, "apply", "--whitespace=nowarn", data=patch)
            if not task.get("implementation_file"):
                git(target, "apply", "--whitespace=nowarn", data=task["test_patch"].encode("utf-8"))
        except subprocess.CalledProcessError as exc:
            return {"passed": False, "returncode": None, "log": exc.stderr.decode(errors="replace")}
        if task.get("implementation_file"):
            (target / "official_test.py").write_text(task["official_test"], encoding="utf-8")
            command, expected = "python3 -B -m unittest -v official_test", task["official_test_names"]
        else:
            command, expected = test_command(task), task["FAIL_TO_PASS"] + task["PASS_TO_PASS"]
        result = test_result(args.bwrap, args.deps, target, command)
        if result["passed"] and any(name not in result["log"] for name in expected):
            result.update(passed=False, log=result["log"] + "\nThe evaluator did not report every required test.\n")
        return result


def prepare_exercises(dataset, args, root):
    root.mkdir()
    tasks = []
    for task in dataset["tasks"][:args.count]:
        task["base_commit"] = dataset["source_revision"]
        name, filename = task["instance_id"], task["implementation_file"]
        if Path(name).name != name or Path(filename).name != filename or not filename.endswith(".py"):
            raise ValueError(f"Unexpected exercise path: {name}, {filename}")
        src = root / name
        src.mkdir()
        (src / ".gitignore").write_text("__pycache__/\n", encoding="utf-8")
        (src / filename).write_text("", encoding="utf-8")
        (src / "public_test.py").write_text(task["public_test"], encoding="utf-8")
        empty = check_candidate(task, args, root, b"")
        with tempfile.TemporaryDirectory(prefix="oc-exercise-reference-") as directory:
            reference = Path(directory)
            (reference / filename).write_text(task["reference"], encoding="utf-8")
            (reference / "public_test.py").write_text(task["public_test"], encoding="utf-8")
            (reference / "official_test.py").write_text(task["official_test"], encoding="utf-8")
            public = test_result(args.bwrap, args.deps, reference, test_command(task))
            official = test_result(args.bwrap, args.deps, reference, "python3 -B -m unittest -v official_test")
        controls = args.out / "controls" / name
        controls.mkdir(parents=True, exist_ok=True)
        for label, result in (("empty", empty), ("reference-public", public), ("reference-official", official)):
            (controls / f"{label}.log").write_text(result["log"], encoding="utf-8")
        if (empty["passed"] or empty["returncode"] != 1 or not public["passed"] or not official["passed"]
                or any(case not in official["log"] for case in task["official_test_names"])):
            raise RuntimeError(f"Exercise control failed: {name}; inspect {controls}")
        tasks.append(task)
        print("CONTROL", name, "empty implementation failed; reference passed public and full suite", flush=True)
    return tasks


def prepare_sources(tasks, args, root):
    root.mkdir()
    tested = []
    for task in tasks:
        name = task["instance_id"]
        src = root / name
        src.mkdir()
        with tarfile.open(args.data / "archives" / f"{name}.tar.gz") as archive:
            for member in archive:
                parts = PurePosixPath(member.name).parts
                if len(parts) > 1:
                    member.name = str(PurePosixPath(*parts[1:]))
                    archive.extract(member, src, filter="data")
        baseline = check_candidate(task, args, root, b"")
        reference = check_candidate(task, args, root, task["patch"].encode("utf-8"))
        expected_tests = task["FAIL_TO_PASS"] + task["PASS_TO_PASS"]
        public = test_result(args.bwrap, args.deps, src, test_command(task))
        valid = (not baseline["passed"] and reference["passed"] and public["passed"]
                 and all(test in reference["log"] for test in expected_tests)
                 and all(test in baseline["log"] for test in task["FAIL_TO_PASS"]))
        control = args.out / "controls" / name
        control.mkdir(parents=True, exist_ok=True)
        for label, result in (("base", baseline), ("gold", reference), ("public", public)):
            (control / f"{label}.log").write_text(result["log"], encoding="utf-8")
        print("CONTROL", name, valid, "base", baseline["returncode"], "gold", reference["returncode"],
              "public", public["returncode"], flush=True)
        if valid:
            tested.append(task)
            if len(tested) == args.count:
                break
    if len(tested) != args.count:
        raise RuntimeError(f"Only {len(tested)} cases passed the environment controls")
    return tested


def client_config(framework):
    values = {}
    for line in (framework / "configs" / ".env").read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.lstrip().startswith("#"):
            key, value = line.split("=", 1)
            values[key.strip()] = value.strip().strip('"').strip("'")
    endpoint = urlsplit(values["OPENCOLLAB_BASE_URL"])
    if (endpoint.scheme, endpoint.hostname) != ("https", "api.deepseek.com"):
        raise ValueError("Expected the configured DeepSeek HTTPS endpoint")
    return {"model": MODEL, "provider": values["OPENCOLLAB_PROVIDER"], "api_key": values["OPENCOLLAB_API_KEY"],
            "base_url": values["OPENCOLLAB_BASE_URL"],
            "config": {"thinking": False, "temperature": 0.2, "llm_max_retries": 1, "llm_timeout": 45}}


async def run_one(task, arm, repeat, args, sources, client, semaphore):
    import run_main

    async with semaphore:
        name = task["instance_id"]
        destination = args.out / arm / f"{repeat:02d}" / name
        record_path = destination / "record.json"
        if record_path.is_file():
            return
        destination.mkdir(parents=True, exist_ok=True)
        print("START", arm, name, repeat, flush=True)
        with tempfile.TemporaryDirectory(prefix="oc-team-run-") as tmp:
            work = Path(tmp)
            root = work / "task"
            base = initialize(task, root, sources)
            framework = args.baseline if arm == "original-team" else args.framework
            run_main.BWRAP = args.bwrap
            command = run_main.namespace(framework, work, Path(__file__).resolve())
            position = command.index("--")
            delivery = Path(__file__).with_name("official_worker.py")
            dependency_mount = ["--ro-bind", str(args.deps), "/case-deps"] if args.deps else ["--dir", "/case-deps"]
            command[position:position] = dependency_mount + ["--ro-bind", str(delivery), "/tools/verified_delivery.py"]
            command.append("--worker")
            request = {"arm": arm, "client": client, "issue": task["problem_statement"],
                       "implementation_file": task.get("implementation_file"), "interface": task.get("interface"),
                       "budget": args.budget, "timeout": args.timeout}
            process = await asyncio.create_subprocess_exec(*command, stdin=-1, stdout=-1, stderr=-1)
            try:
                stdout, stderr = await asyncio.wait_for(process.communicate(json.dumps(request).encode()), args.timeout + 70)
            except TimeoutError:
                process.kill()
                stdout, stderr = await process.communicate()
            log = (stdout + stderr).decode(errors="replace").replace(client["api_key"], "[redacted]")
            (destination / "runtime.log").write_text(log, encoding="utf-8")
            result = work / "result.json"
            if result.is_file() and process.returncode == 0:
                record = json.loads(result.read_text(encoding="utf-8"))
            else:
                record = {"status": "runner_error", "reason": f"Worker exited {process.returncode}",
                          "tokens": None, "elapsed_s": None}
            patch = git(root, "diff", "--binary", base)
            (destination / "candidate.patch").write_bytes(patch)
            allowed = guarded_source(root, base, task.get("implementation_file"))
            final = check_candidate(task, args, sources, patch) if allowed else {
                "passed": False, "returncode": None, "log": "No eligible source patch or edits outside implementation scope",
            }
            (destination / "evaluation.log").write_text(final.pop("log"), encoding="utf-8")
            record.update(arm=arm, case=name, repeat=repeat, base_commit=task["base_commit"], allowed_patch=allowed,
                          passed=final["passed"], evaluator_returncode=final["returncode"], model=MODEL,
                          budget=args.budget, timeout_s=args.timeout)
            if (work / "trace").is_dir():
                shutil.copytree(work / "trace", destination / "trace", dirs_exist_ok=True)
            run_main.write_json(record_path, record)
        print("END", arm, name, repeat, record["status"], record["passed"], record["tokens"], flush=True)


async def worker():
    from opencollab import OpenCollab, __version__
    from opencollab.adapters.env import LocalEnvironment

    root = Path("/run/task")
    request = json.load(sys.stdin)
    original_exec = LocalEnvironment.exec_cmd

    async def isolated_exec(environment, cmd, timeout=120.0, *, input_bytes=None):
        args = box("/tools/bwrap") + ["--bind", "/run", "/run", "--bind", "/tmp", "/tmp",
                                     "--ro-bind", "/case-deps", "/case-deps", "--chdir", environment.workspace]
        args += env_options("/case-deps") + ["--", "/bin/sh", "-c", cmd]
        return await original_exec(environment, shlex.join(args), timeout, input_bytes=input_bytes)

    LocalEnvironment.exec_cmd = isolated_exec
    client = OpenCollab(root, environment=LocalEnvironment(str(root)), **request["client"])
    implementation_file = request.get("implementation_file")
    if implementation_file:
        task = (
            f"Implement {implementation_file} from an empty file using only the standard library. "
            "Change only that implementation file; preserve the public tests and runner. "
            "Run `sh test_public.sh` for the public checks. You can design extra local checks in /tmp. "
            f"\n\n{request['issue']}\n\nRequired Python interface:\n{request['interface']}"
        )
    else:
        task = (
            "Implement the reported SymPy bug fix in this checkout and deliver the resulting workspace. "
            "Change only SymPy implementation Python files; preserve all tests and the runner. "
            "Run `sh test_public.sh` for the existing regression suite. Build additional local checks in /tmp if needed. "
            "The task starts at the public repository snapshot for this issue.\n\n"
            f"{request['issue']}"
        )
    delivery = None
    options = {}
    if request["arm"] == "direct-team":
        from verified_delivery import VerifiedTeamDelivery

        class RepositoryDelivery(VerifiedTeamDelivery):
            async def verify_and_adopt(self, sha):
                try:
                    paths = self.git("diff", "--name-only", "--no-renames", "-z", self.base, sha).decode().split("\0")
                    if not source_only(paths, implementation_file):
                        return "Provide an implementation patch and leave all test files unchanged."
                    if implementation_file:
                        mode = self.git("ls-tree", sha, "--", implementation_file).split(maxsplit=1)
                        if not mode or mode[0] not in (b"100644", b"100755"):
                            return "The implementation must be a regular Python file."
                    with tempfile.TemporaryDirectory(prefix="repo-public-") as temp:
                        with tarfile.open(fileobj=io.BytesIO(self.git("archive", sha))) as archive:
                            archive.extractall(temp, filter="data")
                        test_env = LocalEnvironment(temp)
                        result = await test_env.exec_cmd("sh test_public.sh", timeout=55)
                        if result.returncode:
                            return f"Public suite failed: {(result.stderr or result.stdout)[-650:]}"
                    if self.git("status", "--porcelain", "--untracked-files=all"):
                        return "The delivery workspace has uncommitted changes."
                    self.git("checkout", "--detach", sha)
                except (OSError, subprocess.SubprocessError, tarfile.TarError):
                    return "Could not verify the exact candidate commit."
                return None

        delivery = RepositoryDelivery(root, None)
        options = {"team_message_handler": delivery, "seat_budget": "shared"}
        task += (
            "\nCoder: send CANDIDATE <full SHA> to Analyst and Tester. Tester: check that exact commit with "
            "`sh test_public.sh` and behavior from the issue. Send PASS <full SHA> to Analyst only after it passes. "
            "The runner independently replays the public suite and then delivers that commit."
        )
    start = perf_counter()
    result = await client.team(task, config="/config/team.collab.yaml", prebuild_team=True, use_worktrees=True,
                               serialize_turns=True, allow_unisolated_shell=True,
                               budget=request["budget"], timeout=request["timeout"],
                               artifacts="/run/trace", **options)
    record = {"status": str(result.status), "reason": result.reason, "tokens": result.tokens,
              "elapsed_s": round(perf_counter() - start, 3), "failures": result.agent_failures,
              "opencollab": __version__}
    if delivery is not None:
        record["verified_commit"] = delivery.delivered
        if result.status == "completed" and delivery.delivered is None:
            record.update(status="stopped", reason="No candidate passed verified delivery")
    Path("/run/result.json").write_text(json.dumps(record, default=str, ensure_ascii=False), encoding="utf-8")


async def run(args, tasks, sources):
    semaphore = asyncio.Semaphore(args.parallel)
    client = client_config(args.framework)
    if args.pilot_first:
        pilot = next(task for task in tasks if not args.cases or task["instance_id"] in args.cases)
        await asyncio.gather(*(run_one(pilot, arm, args.repeats[0], args, sources, client, semaphore) for arm in ARMS))
        for arm in ARMS:
            path = args.out / arm / f"{args.repeats[0]:02d}" / pilot["instance_id"]
            result = json.loads((path / "record.json").read_text(encoding="utf-8"))
            if "insufficient_balance_error" in str(result.get("reason")):
                raise RuntimeError(f"Pilot stopped because the model API reported insufficient balance: {path}")
            if result["status"] == "runner_error" or not result["tokens"] or not (path / "trace").is_dir():
                raise RuntimeError(f"Pilot did not exercise the normal Team entry point: {path}")
    jobs = [run_one(task, arm, repeat, args, sources, client, semaphore) for repeat in args.repeats
            for task in tasks if not args.cases or task["instance_id"] in args.cases
            for arm in (ARMS if repeat % 2 else reversed(ARMS))]
    results = await asyncio.gather(*jobs, return_exceptions=True)
    for result in results:
        if isinstance(result, BaseException):
            print("HARNESS ERROR", type(result).__name__, str(result), flush=True)
    return int(any(isinstance(result, BaseException) for result in results))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    dataset = parser.add_mutually_exclusive_group(required=True)
    dataset.add_argument("--data", type=Path)
    dataset.add_argument("--exercises", type=Path)
    parser.add_argument("--deps", type=Path)
    parser.add_argument("--framework", type=Path)
    parser.add_argument("--baseline", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--parallel", type=int, default=6)
    parser.add_argument("--count", type=int)
    parser.add_argument("--budget", type=int)
    parser.add_argument("--timeout", type=int)
    parser.add_argument("--repeats", type=int, nargs="+", choices=(1, 2, 3))
    parser.add_argument("--cases", nargs="+")
    parser.add_argument("--preflight-only", action="store_true")
    parser.add_argument("--pilot-first", action="store_true")
    args = parser.parse_args()
    if args.data and not args.deps:
        parser.error("SWE-bench requires --deps")
    if not args.preflight_only and (not args.framework or not args.baseline):
        parser.error("Live runs require --framework and --baseline")
    args.budget = args.budget if args.budget is not None else (150_000 if args.exercises else BUDGET)
    args.timeout = args.timeout if args.timeout is not None else (90 if args.exercises else TIMEOUT)
    if min(args.budget, args.timeout, args.parallel) <= 0 or args.count is not None and args.count <= 0:
        parser.error("Budget, timeout, parallelism, and task count must be positive")
    args.repeats = tuple(dict.fromkeys(args.repeats or ((1,) if args.exercises else (1, 2, 3))))
    args.bwrap = Path(os.environ["BWRAP"]).resolve(strict=True)
    subprocess.run(box(args.bwrap) + ["--tmpfs", "/tmp"] + env_options("") +
                   ["--", "/bin/sh", "-c", "printf 'ready\\n' | awk 'NR == 1 { print }'"],
                   timeout=10, check=True, capture_output=True)
    with tempfile.TemporaryDirectory(prefix="oc-team-sources-") as tmp:
        sources = Path(tmp) / "base"
        if args.exercises:
            exercises = json.loads(args.exercises.read_text(encoding="utf-8"))
            if args.count and args.count > len(exercises["tasks"]):
                parser.error(f"The exercise dataset has {len(exercises['tasks'])} cases")
            tasks = prepare_exercises(exercises, args, sources)
        else:
            args.count = args.count or 5
            candidates = json.loads((args.data / "candidates.json").read_text(encoding="utf-8"))
            tasks = prepare_sources(candidates, args, sources)
        if args.cases:
            missing = set(args.cases) - {task["instance_id"] for task in tasks}
            if missing:
                parser.error(f"Cases outside this cohort: {', '.join(sorted(missing))}")
        fields = ("instance_id", "base_commit", "test_files", "FAIL_TO_PASS", "PASS_TO_PASS", "category",
                  "difficulty", "implementation_file", "public_test_names", "official_test_names")
        selected = [{key: task[key] for key in fields if key in task}
                    for task in tasks]
        (args.out / "selected.json").write_text(json.dumps(selected, indent=2), encoding="utf-8")
        return 0 if args.preflight_only else asyncio.run(run(args, tasks, sources))


if __name__ == "__main__":
    if sys.argv[1:] == ["--worker"]:
        asyncio.run(worker())
    else:
        raise SystemExit(main())
