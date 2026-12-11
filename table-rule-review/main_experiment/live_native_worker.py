"""Run native SDK baselines in a fixture with a B commit during the candidate's tool call."""

import asyncio
from contextlib import suppress
import json
from pathlib import Path
import subprocess
import sys
import time

import yaml

from live_dependency import c_repair_prompt, public_verification, publish_update
from official_worker import Candidate, Candidates, LocalEnvironment, OpenCollab, builtin_tools, profile_tool_limits, profile_tool_names
from three_file import CODE, draft_probe_failures


class Publisher:
    def __init__(self, root, request):
        self.root = root
        self.arm = request["arm"]
        self.new_files = {"a.py": request["new_a"], "b.py": request["new_b"]}
        self.old_files = {name: (root / name).read_text(encoding="utf-8") for name in self.new_files}
        self.candidates = {}
        self.seen = set()
        self.commits = {}
        self.events = []

    def publish(self, workspace):
        if workspace not in self.commits:
            self.commits[workspace] = publish_update(workspace, self.new_files["a.py"], self.new_files["b.py"])
        return self.commits[workspace]

    def workspaces(self):
        if self.arm == "Duo":
            return self.candidates.copy()
        if self.arm != "Team":
            return {self.root: "single"}
        result = subprocess.check_output(["git", "worktree", "list", "--porcelain", "-z"], cwd=self.root)
        return {Path(field[len(b"worktree "):].decode()): "team" for field in result.split(b"\0")
                if field.startswith(b"worktree ")}

    async def watch(self):
        while True:
            for work, label in self.workspaces().items():
                mailbox = work / ".live-dependency"
                request = mailbox / "request.json"
                if work in self.seen or not request.is_file():
                    continue
                data = json.loads(request.read_text(encoding="utf-8"))
                label = data.get("role") or label
                self.events.append({"event": "c_registered_calls", "actor": label, "functions": data["functions"]})
                commit = self.publish(work)
                if self.arm == "Team" and work != self.root:
                    self.publish(self.root)
                self.events.append({"event": "b_published", "actor": label, "commit": commit, "c_active": True})
                self.seen.add(work)
                reply = mailbox / "reply.tmp"
                reply.write_text(json.dumps({"message": "Checkpoint complete. Continue the task."}), encoding="utf-8")
                reply.replace(mailbox / "reply.json")
            await asyncio.sleep(0.04)

    def finish(self):
        if self.root not in self.commits and all(
            (self.root / name).is_file() and (self.root / name).read_text(encoding="utf-8") == source
            for name, source in self.old_files.items()
        ):
            commit = self.publish(self.root)
            self.events.append({"event": "b_materialized_in_delivery", "commit": commit})


class LiveCandidate(Candidate):
    def __init__(self, source, label, publisher):
        super().__init__(source)
        self.publisher = publisher
        publisher.candidates[self.path] = label

    async def diff(self, exclude_paths=()):
        if self.path in self.publisher.commits:
            upstream_paths = [name for name, text in self.publisher.new_files.items()
                              if (self.path / name).is_file() and (self.path / name).read_text(encoding="utf-8") == text]
            exclude_paths = (*exclude_paths, *upstream_paths)
        return await super().diff(exclude_paths)

    async def cleanup(self):
        self.publisher.candidates.pop(self.path, None)
        await super().cleanup()


class LiveCandidates(Candidates):
    def __init__(self, environment, publisher):
        super().__init__(environment)
        self.publisher = publisher

    async def acquire(self, label):
        return LiveCandidate(self._workspace, label, self.publisher)


async def write_repair(ctx, inputs):
    return await ctx.agent(inputs["prompt"], schema=CODE, label=inputs["label"], tools=[], thinking=False)


async def verify_delivery(root, request, publisher, result, started):
    c_path = root / "c.py"
    unsafe_path = c_path.is_symlink() or (c_path.exists() and not c_path.is_file())
    draft = c_path.read_text(encoding="utf-8") if c_path.is_file() and not unsafe_path else ""
    before = publisher.old_files["a.py"]
    latest = publisher.new_files["a.py"]
    if root in publisher.commits:
        latest = subprocess.check_output(["git", "show", f"{publisher.commits[root]}:a.py"], cwd=root).decode("utf-8")
    verification = public_verification(before, latest, draft)
    failures = verification["initial_failures"]
    publisher.events.append({"event": "c_verified", "passed": not failures})
    if not failures:
        return verification

    arm = request["arm"]
    role, label = "Single2 中负责 c.py 的智能体", "single2-c-repair"
    if arm == "Team":
        role, label = "Team 中负责 c.py 的 Coder", "team-coder-repair"
    if arm == "Duo":
        output = result.output if isinstance(result.output, dict) else {}
        chosen = output.get("adopted") or output.get("winner")
        if chosen not in ("A", "B"):
            verification["repair_skipped"] = "no_selected_duo_candidate"
            return verification
        role, label = f"Duo 中负责这份 c.py 的候选 {chosen}", f"duo-candidate-{chosen.lower()}-repair"
    verification["repair_role"] = label
    remaining = request["budget"] - result.tokens
    seconds = request["timeout"] - (time.monotonic() - started)
    if unsafe_path or remaining <= 0 or seconds <= 0:
        verification["repair_skipped"] = "invalid_c_path" if unsafe_path else "budget_or_deadline_exhausted"
        return verification

    verification["repair_attempted"] = True
    publisher.events.append({"event": "c_repair_started", "role": label})
    prompt = c_repair_prompt(before, draft, failures, f"工作区中 B 提交的新版 a.py：\n{latest}", role=role)
    client = OpenCollab(root, **request["client"])
    repair = await client.workflow(write_repair, {"prompt": prompt, "label": label}, limit_mode="explicit",
                                   budget=remaining, timeout=seconds, artifacts="/run/trace/repair")
    verification.update(repair_tokens=repair.tokens, repair_status=str(repair.status),
                        repair_reason=str(repair.reason), repair_failures=repair.agent_failures)
    repaired = (repair.output or {}).get("code")
    if repaired:
        c_path.write_text(repaired, encoding="utf-8")
        verification["final_failures"] = draft_probe_failures(latest, repaired, verification["probes"], require_helper_result=True)
    publisher.events.append({"event": "c_repair_finished", "role": label, "submitted": bool(repaired),
                             "passed": not verification["final_failures"]})
    return verification


async def run():
    request = json.load(sys.stdin)
    root = Path("/run/task")
    env = LocalEnvironment(str(root))
    client = OpenCollab(root, environment=env, **request["client"])
    arm, goal = request["arm"], request["goal"]
    publisher = Publisher(root, request)
    options = dict(budget=request["budget"], timeout=request["timeout"], artifacts="/run/trace")
    started = time.monotonic()
    publisher.events.append({"event": "workflow_started"})
    watcher = asyncio.create_task(publisher.watch())
    try:
        if arm == "Single2":
            tools = builtin_tools(*profile_tool_names("single2"), headless=False,
                                  limits=profile_tool_limits("single2"))
            result = await client.agent(goal, profile="single2", tools=tools, **options)
        elif arm == "Duo":
            result = await client.workflow("duo", {"goal": goal, "submission_mode": "working_tree"},
                                           candidate_workspace=LiveCandidates(env, publisher),
                                           limit_mode="explicit", **options)
        elif arm == "Team":
            config = yaml.safe_load(Path("/config/team.collab.yaml").read_text(encoding="utf-8"))
            config["roles"]["coder"]["prompt"] += (
                "\n本实验只交付 c.py。使用自己的工作区，先阅读旧版 a.py。在写完 c.py 前运行 "
                "python3 register_upstream.py --role coder <c.py 将调用的 a.py 函数名>。"
                "工具返回后，可用 git show HEAD -- a.py 查看共享依赖的最新改动，再继续完成 c.py。"
            )
            config_path = Path("/run/team.live.yaml")
            config_path.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
            result = await client.team(goal, config=str(config_path), prebuild_team=True, use_worktrees=True,
                                       serialize_turns=True, seat_budget="equal", allow_unisolated_shell=True, **options)
        else:
            raise ValueError(arm)
    finally:
        watcher.cancel()
        with suppress(asyncio.CancelledError):
            await watcher
    publisher.events.append({"event": "workflow_finished"})
    publisher.finish()
    required = {"Single2": {"single"}, "Team": {"coder"}, "Duo": {"dual-coder-contract-a", "dual-coder-contract-b"}}[arm]
    actual = {event["actor"] for event in publisher.events if event["event"] == "b_published"}
    verification = await verify_delivery(root, request, publisher, result, started)
    payload = dict(status=str(result.status), reason=str(result.reason), initial_tokens=result.tokens,
                   tokens=result.tokens + verification["repair_tokens"], verification=verification,
                   elapsed_s=round(time.monotonic() - started, 3), events=publisher.events,
                   timing_matched=required <= actual, output=result.output, failures=result.agent_failures)
    Path("/run/result.json").write_text(json.dumps(payload, default=str, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(run())
