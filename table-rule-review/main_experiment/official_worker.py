"""OpenCollab SDK entry points, executed inside a per-run Linux namespace."""
import asyncio
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import time

from opencollab import OpenCollab
from opencollab.adapters.candidate_workspace import EnvCandidateWorkspace
from opencollab.adapters.env import LocalEnvironment
from opencollab.application.scheduler_types import TeamMessageDecision
from opencollab.tools import builtin_tools, profile_tool_limits, profile_tool_names


class CandidateEnvironment(LocalEnvironment):
    """A candidate shell can see only its independent checkout and system binaries."""
    process_isolated = True

    async def exec_cmd(self, cmd, timeout=120, *, input_bytes=None):
        args = ["/tools/bwrap", "--unshare-all", "--die-with-parent", "--clearenv",
                "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
                "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64",
                "--ro-bind", "/etc/alternatives", "/etc/alternatives",
                "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp",
                "--bind", self.workspace, self.workspace, "--chdir", self.workspace,
                "--setenv", "PATH", "/usr/bin:/bin", "--setenv", "LC_ALL", "C.UTF-8",
                "--setenv", "PYTHONDONTWRITEBYTECODE", "1",
                "--", "/bin/bash", "-c", cmd]
        return await super().exec_cmd(shlex.join(args), timeout, input_bytes=input_bytes)


class Candidate:
    def __init__(self, source):
        self.tmp = tempfile.TemporaryDirectory(prefix="duo-candidate-")
        self.path = Path(self.tmp.name)
        subprocess.run(["git", "clone", "-q", "--no-local", str(source), "."],
                       cwd=self.path, check=True)
        subprocess.run(["git", "remote", "remove", "origin"], cwd=self.path, check=True)
        self.base = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=self.path, text=True).strip()
        self.environment = CandidateEnvironment(str(self.path))

    async def diff(self, exclude_paths=()):
        subprocess.run(["git", "add", "-A"], cwd=self.path, check=True)
        return subprocess.check_output(["git", "diff", "--cached", "--binary", self.base, "--", ".",
                                        *[f":(exclude){p}" for p in exclude_paths]], cwd=self.path, text=True)

    async def cleanup(self):
        await self.environment.cleanup()
        self.tmp.cleanup()


class Candidates(EnvCandidateWorkspace):
    async def acquire(self, label):
        return Candidate(self._workspace)


def handoff_sha(label, summary, content):
    fields = (summary.strip(), content.strip())
    if not any(re.match(rf"{label}\b", field, re.IGNORECASE) for field in fields):
        return None
    for field in fields:
        match = re.match(rf"{label}\s+`?([0-9a-f]{{40}})\b", field, re.IGNORECASE)
        if match:
            return match[1].lower()
    refs = set(re.findall(r"\b[0-9a-f]{40}\b", " ".join(fields)))
    return refs.pop() if len(refs) == 1 else None


class VerifiedTeamDelivery:
    """Deliver the Coder's commit after the Tester reports it and the checks pass."""

    def __init__(self, root, checks):
        self.root = root
        self.checks = checks
        self.base = self.git("rev-parse", "HEAD").strip().decode()
        self.candidate = None
        self.seen_candidates = set()
        self.delivered = None

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.root, stderr=subprocess.PIPE, timeout=10)

    async def verify_and_adopt(self, sha):
        try:
            if self.git("cat-file", "-t", sha).strip() != b"commit":
                return "Candidate is not a Git commit."
            paths = self.git("diff", "--name-only", "--no-renames", "-z", self.base, sha).split(b"\0")
            if set(paths) - {b"", b"c.py"}:
                return "The candidate changed files outside c.py."
            mode = self.git("ls-tree", sha, "--", "c.py").split(maxsplit=1)
            if not mode or mode[0] not in (b"100644", b"100755"):
                return "The candidate needs a regular c.py file."
            with tempfile.TemporaryDirectory(prefix="team-verify-") as temp:
                work = Path(temp)
                for name in ("a.py", "b.py", "test_public.py"):
                    (work / name).write_bytes(self.git("show", f"{self.base}:{name}"))
                (work / "c.py").write_bytes(self.git("show", f"{sha}:c.py"))
                code = (
                    "import c, json\n"
                    f"checks = json.loads({json.dumps(self.checks)!r})\n"
                    "call = getattr(c, checks['function'])\n"
                    "for args, expected in checks['examples']:\n"
                    "    actual = call(*args)\n"
                    "    assert type(actual) is type(expected) and actual == expected, (args, expected, actual)\n"
                )
                environment = CandidateEnvironment(str(work))
                try:
                    result = await environment.exec_cmd(
                        f"python3 -B test_public.py && python3 -B -c {shlex.quote(code)}", timeout=10,
                    )
                finally:
                    await environment.cleanup()
                if result.returncode:
                    return f"Acceptance failed: {(result.stderr or result.stdout).strip()[-400:]}"
            if self.git("status", "--porcelain", "--untracked-files=all"):
                return "The delivery workspace has uncommitted changes."
            self.git("checkout", "--detach", sha)
        except (OSError, subprocess.SubprocessError):
            return "Could not verify or check out the candidate."
        return None

    async def __call__(self, sender, recipient, summary, content):
        if recipient != "analyst":
            return None
        if sender == "coder":
            sha = handoff_sha("CANDIDATE", summary, content)
            if sha is not None:
                if sha in self.seen_candidates:
                    return TeamMessageDecision("This candidate is already registered.")
                self.seen_candidates.add(sha)
                self.candidate = sha
            return None
        if sender != "tester":
            return None
        sha = handoff_sha("PASS", summary, content)
        if sha is None:
            return None
        if sha != self.candidate:
            return TeamMessageDecision("Error: PASS must refer to the latest Coder candidate.")
        failure = await self.verify_and_adopt(sha)
        if failure:
            return TeamMessageDecision(f"Error: {failure} Send a failure report to the Coder for a new candidate.")
        self.delivered = sha
        return TeamMessageDecision("Verified and delivered automatically.", f"Delivered verified commit {sha}.")


async def main():
    request = json.load(sys.stdin)
    root = Path("/run/task")
    env = LocalEnvironment(str(root))
    client = OpenCollab(root, environment=env, **request["client"])
    arm, goal = request["arm"], request["goal"]
    opts = dict(budget=request["budget"], timeout=180, artifacts="/run/trace")
    start = time.perf_counter()
    delivery = None
    if arm == "Single2":
        tools = builtin_tools(*profile_tool_names("single2"), headless=False,
                              limits=profile_tool_limits("single2"))
        result = await client.agent(goal, profile="single2", tools=tools, **opts)
    elif arm == "Duo":
        result = await client.workflow("duo", {"goal": goal, "submission_mode": "working_tree"},
                                       candidate_workspace=Candidates(env), limit_mode="explicit", **opts)
    elif arm == "Team":
        if request.get("team_checks") is not None:
            goal += (
                "\nTeam 验收必须对 Coder 交付的 Git 提交运行 python3 -B test_public.py，"
                "并针对上游差异涉及的边界输入检查 produce_c 是否仍返回整数 value + 10。"
            )
            delivery = VerifiedTeamDelivery(root, request["team_checks"])
            goal += (
                "\nTester 请将 PASS <完整 SHA> 发给 Analyst。"
                "程序会核对并在通过验收后自动交付。Analyst 只负责分派任务并等待验收。"
            )
        result = await client.team(goal, config="/config/team.collab.yaml", prebuild_team=True,
                                   **({"team_message_handler": delivery} if delivery is not None else {}),
                                   seat_budget=request["team_seat_budget"],
                                   use_worktrees=True, serialize_turns=True, allow_unisolated_shell=True, **opts)
    else:
        raise ValueError(arm)
    elapsed = time.perf_counter() - start
    payload = dict(status=str(result.status), reason=str(result.reason), tokens=result.tokens,
                   elapsed_s=round(elapsed, 3), metrics=result.metrics, output=result.output,
                   failures=result.agent_failures)
    if delivery is not None:
        payload["verified_commit"] = delivery.delivered
        if result.status == "completed" and delivery.delivered is None:
            payload.update(status="stopped", reason="No candidate passed verified delivery")
    Path("/run/result.json").write_text(json.dumps(payload, default=str, ensure_ascii=False))


if __name__ == "__main__":
    asyncio.run(main())
