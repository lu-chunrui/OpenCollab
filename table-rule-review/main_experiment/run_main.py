"""Run the five fixed checkpoints on OpenCollab. Invoke with the project's WSL Python."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

from opencollab import OpenCollab


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, default=str), encoding="utf-8")


def git(root, *args):
    subprocess.run(["git", *args], cwd=root, check=True, capture_output=True)


def make_task(root, case):
    root.mkdir()
    git(root, "init", "-q")
    git(root, "config", "user.name", "Experiment")
    git(root, "config", "user.email", "experiment@example.invalid")
    files = {"a.py": A_V2, "b.py": case.b, "c.py": case.c_draft,
             ".gitignore": "__pycache__/\n.pytest_cache/\n",
             "test_public.py": "from c import produce_c\n\nif __name__ == '__main__':\n    assert produce_c(0) == 10\n"}
    for name, source in files.items():
        (root / name).write_text(source)
    git(root, "add", ".")
    git(root, "commit", "-qm", "Downstream draft against previous upstream")
    (root / "a.py").write_text(case.v3 or A_V2)
    git(root, "add", "a.py")
    git(root, "commit", "--allow-empty", "-qm", "Upstream update delivered before downstream submission")


def grade(root, case):
    files = {}
    for name in ("a.py", "b.py", "c.py"):
        path = root / name
        files[name] = path.read_text() if path.is_file() and not path.is_symlink() and path.stat().st_size < 100000 else ""
    latest = case.v3 or A_V2
    c = check(latest, files["c.py"], "c", 10)
    return dict(passed=c["passed"] and files["a.py"] == latest and files["b.py"] == case.b,
                c_check=c, upstream_preserved=files["a.py"] == latest,
                b_preserved=files["b.py"] == case.b, final_c=files["c.py"])


def namespace(framework, work, worker):
    lib = Path(next(p for p in sys.path if p.endswith("site-packages")))
    args = [str(BWRAP), "--unshare-all", "--share-net", "--die-with-parent", "--clearenv",
            "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
            "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp",
            "--ro-bind", "/etc/ssl", "/etc/ssl", "--ro-bind", "/etc/resolv.conf", "/etc/resolv.conf",
            "--ro-bind", "/etc/hosts", "/etc/hosts", "--ro-bind", "/etc/alternatives", "/etc/alternatives",
            "--ro-bind", str(lib), "/packages",
            "--ro-bind", str(framework / "opencollab"), "/framework/opencollab",
            "--ro-bind", str(framework / "configs/team.collab.yaml"), "/config/team.collab.yaml",
            "--ro-bind", str(worker), "/tools/official_worker.py", "--ro-bind", str(BWRAP), "/tools/bwrap",
            "--bind", str(work), "/run", "--chdir", "/run/task"]
    env = dict(PATH="/usr/bin:/bin", HOME="/tmp", LC_ALL="C.UTF-8", PYTHONDONTWRITEBYTECODE="1",
               PYTHONPATH="/packages:/framework", GIT_AUTHOR_NAME="Experiment", GIT_COMMITTER_NAME="Experiment",
               GIT_AUTHOR_EMAIL="experiment@example.invalid", GIT_COMMITTER_EMAIL="experiment@example.invalid")
    for key,value in env.items():
        args.extend(["--setenv", key, value])
    return args + ["--", "/usr/bin/python3", "-B", "/tools/official_worker.py"]


async def run_one(name, arm, context, semaphore):
    async with semaphore:
        case = CASES[name]
        saved = context.out / (name + "__" + arm)
        if (saved / "record.json").exists():
            previous = json.loads((saved / "record.json").read_text())
            if previous.get("sdk_token_budget", 32_000) != context.budget:
                raise ValueError(f"{saved} contains a different budget; select a new output directory")
            if arm == "Team" and previous.get("team_seat_budget", "equal") != context.team_seat_budget:
                raise ValueError(f"{saved} contains a different Team budget mode; select a new output directory")
            if arm == "Team" and "verified_commit" not in previous:
                raise ValueError(f"{saved} predates automatic verified delivery; select a new output directory")
            return
        saved.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(prefix="oc-checkpoint-") as tmp:
            work, start = Path(tmp), time.monotonic()
            root = work / "task"
            make_task(root, case)
            latest = case.v3 or A_V2
            before = check(A_V2, case.c_draft, "c", 10)
            after = check(latest, case.c_draft, "c", 10)
            assert before["passed"] and after["passed"] != case.breaks_draft
            assert check(latest, case.b, "b", case.expected_increment)["passed"]
            assert check_update(case, A_V2, latest)["passed"] and check(latest, case.c, "c", 10)["passed"]
            goal = (f"上游已经提交更新。c.py 是基于上一版 a.py 起草的调用代码。检查当前草稿，必要时只修订 c.py，"
                    f"兼容最新 a.py。{C_TASK} {RULES} 不改变已交付的 a.py 和 b.py。"
                    "上游差异见 git diff HEAD~1 HEAD -- a.py；可运行 python3 test_public.py。"
                    "在工作区交付正确的 c.py，原草稿正确时可以保留。")
            print("START", name, arm, flush=True)
            if arm == "draft-impact":
                setup = dict(status="ready", files={"a.v2.py":A_V2, "a.py":latest, "b.py":case.b, "c.draft.py":case.c_draft},
                             c_on_v2=before, c_on_latest=after, b_check={"passed":True})
                client = OpenCollab(root, **context.client)
                start = time.monotonic()
                result = await client.workflow(apply_policy, {"setup":setup, "policy":arm}, limit_mode="explicit",
                                               budget=context.budget, timeout=180, artifacts=str(work/"trace"))
                answer = result.output or {}
                final = answer.get("files",{}).get("c.py")
                if final is not None:
                    (root/"c.py").write_text(final)
                info = dict(status=result.status, reason=result.reason, tokens=result.tokens,
                            elapsed_s=round(time.monotonic()-start,3), notified=answer.get("notified"),
                            decision=answer.get("reason"), failures=result.agent_failures)
            else:
                args = namespace(context.framework, work, Path(__file__).with_name("official_worker.py"))
                proc = await asyncio.create_subprocess_exec(*args,stdin=-1,stdout=-1,stderr=-1)
                request = dict(client=context.client, arm=arm, goal=goal, budget=context.budget,
                               team_seat_budget=context.team_seat_budget)
                if arm == "Team":
                    request["team_checks"] = {
                        "function": "produce_c", "examples": [([value], value + 10) for value in SAMPLES],
                    }
                body = json.dumps(request).encode()
                stdout, stderr = await asyncio.wait_for(proc.communicate(body),timeout=275)
                log = (stdout+stderr).decode(errors="replace").replace(context.client["api_key"],"[redacted]")
                (saved/"runtime.log").write_text(log)
                if proc.returncode or not (work/"result.json").exists():
                    raise RuntimeError(name+" "+arm+" runner: "+log[-1600:])
                info = json.loads((work/"result.json").read_text())
            if (work/"trace").exists():
                shutil.copytree(work/"trace",saved/"trace",dirs_exist_ok=True)
            baseline_tree = subprocess.check_output(["git","rev-parse","HEAD~0^{tree}"],cwd=root,text=True).strip()
            record = dict(case=name, arm=arm, sdk_token_budget=context.budget, draft_c=case.c_draft, draft_passes_old=before["passed"],
                          draft_passes_new=after["passed"], latest_sha256=hashlib.sha256(latest.encode()).hexdigest(),
                          final_head_tree=baseline_tree, **info, **grade(root,case))
            if arm == "Team":
                record["team_seat_budget"] = context.team_seat_budget
            write_json(saved/"record.json",record)
            print("END",name,arm,info["status"],info.get("reason"),info["tokens"],record["passed"],flush=True)


async def run(context):
    sem=asyncio.Semaphore(context.parallel)
    jobs=[run_one(c,a,context,sem) for c in context.cases for a in context.arms]
    outcomes=await asyncio.gather(*jobs,return_exceptions=True)
    for item in outcomes:
        if isinstance(item, BaseException):
            print(type(item).__name__,str(item)[:1800],flush=True)
    return int(any(isinstance(item,BaseException) for item in outcomes))


if __name__ == "__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--project",type=Path,required=True)
    p.add_argument("--out",type=Path,required=True)
    p.add_argument("--cases",nargs="+")
    p.add_argument("--arms",nargs="+",default=["Single2","Duo","Team","draft-impact"])
    p.add_argument("--parallel",type=int,default=4)
    p.add_argument("--budget", type=int, default=150_000, help="SDK token budget per case and method")
    p.add_argument("--team-seat-budget", choices=("shared", "equal"), default="shared",
                   help="Use the remaining team pool or equal cumulative seat caps")
    opts=p.parse_args()
    if opts.budget < 1:
        p.error("--budget must be positive")
    sys.path.insert(0,str(opts.project))
    from three_file import A_V2, BENCHMARK_CASES, CASES, C_TASK, RULES, SAMPLES, apply_policy, check, check_update
    opts.framework=opts.project.parent/"OpenCollab-main"
    opts.cases=opts.cases or BENCHMARK_CASES
    opts.out=opts.out.resolve()
    opts.out.mkdir(exist_ok=True,parents=True)
    values={}
    for line in (opts.framework/"configs/.env").read_text(encoding="utf-8-sig").splitlines():
        if "=" in line and not line.startswith("#"):
            k,v=line.split("=",1)
            values[k.strip()]=v.strip().strip(chr(34)).strip(chr(39))
    from urllib.parse import urlsplit
    url=values["OPENCOLLAB_BASE_URL"]
    assert urlsplit(url).hostname=="api.deepseek.com" and urlsplit(url).scheme=="https"
    opts.client=dict(model="deepseek-flash",provider=values["OPENCOLLAB_PROVIDER"],api_key=values["OPENCOLLAB_API_KEY"],
                     base_url=url,config=dict(thinking=False,temperature=0.2,llm_max_retries=1,llm_timeout=45))
    BWRAP=Path(os.environ.get("BWRAP") or shutil.which("bwrap") or Path(__file__).with_name("bwrap")).resolve()
    os.environ["NO_PROXY"]="api.deepseek.com"
    sys.exit(asyncio.run(run(opts)))
