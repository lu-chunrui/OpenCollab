"""OpenCollab agent phases for a real manifest commit during a repair."""

import asyncio
from contextlib import suppress
import json
from pathlib import Path
import subprocess
import sys
import time

import yaml

from live_native_worker import LiveCandidates, Publisher
from official_worker import CandidateEnvironment, LocalEnvironment, OpenCollab, builtin_tools, profile_tool_limits, profile_tool_names
from three_file import CODE
from workflow import record


class ManifestPublisher(Publisher):
    def __init__(self, root, request):
        self.root = root
        self.arm = request["arm"]
        self.new_files = request["manifest_after"]
        self.old_files = {name: (root / name).read_text(encoding="utf-8") for name in self.new_files}
        self.patch = request["manifest_patch"]
        self.api = request["api"]
        self.renames = request.get("renames", ())
        self.source = request["source"]
        self.candidates, self.commits = {}, {}
        self.seen = set()
        self.events = []

    def publish(self, workspace):
        if workspace not in self.commits:
            def git(*args, data=None):
                return subprocess.run(["git", *args], input=data, cwd=workspace, check=True, capture_output=True).stdout

            mailbox = workspace / ".live-dependency"
            registration = mailbox / "request.json"
            registration_time = registration.stat().st_mtime if registration.is_file() else None
            edited = git("diff", "HEAD", "--name-only", "--", self.source).decode().splitlines()
            git("apply", "--recount", "-", data=self.patch.encode())
            git("add", "--", *self.new_files)
            trailers = [arg for old, new in self.renames for arg in ("--trailer", f"OpenCollab-Rename: {old} -> {new}")]
            git("commit", "--author=B <b@example.invalid>", "--only", "-qm", "B publishes dependency upgrade",
                *trailers, "--", *self.new_files)
            commit = git("rev-parse", "HEAD").decode().strip()
            self.commits[workspace] = commit
            mailbox.mkdir(exist_ok=True)
            (mailbox / "upstream-api.json").write_text(json.dumps(self.api, ensure_ascii=False, indent=2), encoding="utf-8")
            self.events.append({"event": "manifest_committed", "commit": commit, "source_edited_before": edited,
                                "registration_timestamp": registration_time, "commit_timestamp": time.time(),
                                "workspace": str(workspace)})
        return self.commits[workspace]


class Checkpoint:
    name = "register_upstream_calls"
    description = "在完成修复前登记你计划依赖的第三方 API 名称，然后等待 B 提交升级。"
    parameters = record(functions={"type": "array", "items": {"type": "string"}, "maxItems": 24})
    default_timeout = None
    disable_outer_timeout = False

    def __init__(self, publisher):
        self.publisher = publisher
        self.reply = None

    def to_openai_schema(self):
        return dict(type="function", function=dict(name=self.name, description=self.description,
                                                    parameters=self.parameters))

    async def execute_with_runtime(self, params, runtime):
        if self.reply is not None:
            return self.reply
        functions = params["functions"]
        if not isinstance(functions, list) or not all(isinstance(name, str) for name in functions):
            return "请传 API 名称列表。"
        p = self.publisher
        p.events.append({"event": "c_registered_calls", "actor": "live-c", "functions": functions})
        commit = p.publish(p.root)
        p.events.append({"event": "b_published", "actor": "live-c", "commit": commit, "c_active": True})
        matches = {}
        for key, value in p.api.items():
            public_key = ".".join(part for part in key.split(".") if not part.startswith("_") or part == "__init__")
            if any(name and any(k == name or k.endswith("." + name) or k.endswith("." + name + ".__init__")
                                or k == name + ".__init__" for k in (key, public_key)) for name in functions):
                matches[key] = value
        p.events.append({"event": "notice_decided", "functions": sorted(matches)})
        payload = {"message": "检查点完成。继续写调用方代码。"}
        if matches:
            payload["changed_functions"] = dict(list(matches.items())[:8])
        self.reply = json.dumps(payload, ensure_ascii=False)
        return self.reply


async def main():
    request = json.load(sys.stdin)
    root = Path("/run/task")
    arm = request["arm"]
    env = LocalEnvironment(str(root)) if arm == "Duo" and not request.get("repair") else CandidateEnvironment(str(root))
    client = OpenCollab(root, environment=env, **request["client"])
    base_prompt = request["goal"]
    compact = request.get("compact_fixture", False)
    options = dict(budget=request["budget"], timeout=request["timeout"], artifacts=request["artifacts"])
    began = time.monotonic()
    publisher = None
    if request.get("repair"):
        label = request["role"]

        async def repair(ctx, _):
            if compact:
                return await ctx.agent(base_prompt, label=label, schema=CODE, tools=[], thinking=False)
            return await ctx.agent(base_prompt, label=label, thinking=False,
                                   tools=builtin_tools("file_read", "file_write", "apply_patch", "grep", "bash"))

        result = await client.workflow(repair, limit_mode="explicit", **options)
    else:
        publisher = ManifestPublisher(root, request)
        common = ("先阅读旧版工作区，确定负责代码使用的第三方 API，再在完整交付之前登记。"
                  "检查点会由 B 发布锁文件或依赖清单升级。继续修改调用方源码。"
                  "代码库没有上游历史，不能通过网络查找题目的修复。")
        lower = ("用 Bash 运行 python3 register_upstream.py <API名列表>；工具返回后可以检查 Git 提交和 "
                 ".live-dependency/upstream-api.json。")
        if compact:
            common = ("先从旧版 a.py 和 c.py 确认实际调用的函数，然后马上登记这几个名字，"
                      "在修改完成前让 B 提交。登记返回后再完成 c.py。只修改 c.py。")
        if arm == "live-dependency":
            checkpoint = Checkpoint(publisher)

            async def live(ctx, _):
                if compact:
                    old_a = (root / "a.py").read_text(encoding="utf-8")
                    old_c = (root / "c.py").read_text(encoding="utf-8")
                    return await ctx.agent(f"{base_prompt}\n{common}使用 register_upstream_calls 登记。"
                                           "最后用 structured_output 提交完整 c.py。"
                                           f"\n旧版 a.py：\n{old_a}\n旧版 c.py：\n{old_c}",
                                           label="live-c", schema=CODE, tools=[checkpoint], thinking=False)
                tools = [*builtin_tools("file_read", "file_write", "apply_patch", "grep", "bash"), checkpoint]
                return await ctx.agent(f"{base_prompt}\n{common}用 register_upstream_calls 工具登记 API。",
                                       label="live-c", tools=tools, thinking=False)

            result = await client.workflow(live, limit_mode="explicit", **options)
        else:
            watcher = asyncio.create_task(publisher.watch())
            try:
                if arm == "Single2":
                    tools = builtin_tools(*profile_tool_names("single2"), headless=False,
                                          limits=profile_tool_limits("single2"))
                    result = await client.agent(f"{base_prompt}\n{common}{lower}", profile="single2", tools=tools, **options)
                elif arm == "Duo":
                    result = await client.workflow("duo", {"goal": f"{base_prompt}\n{common}{lower}",
                                                           "submission_mode": "working_tree"},
                                                   candidate_workspace=LiveCandidates(env, publisher),
                                                   limit_mode="explicit", **options)
                else:
                    config = yaml.safe_load(Path("/config/team.collab.yaml").read_text(encoding="utf-8"))
                    if compact:
                        config["roles"]["analyst"]["prompt"] += (
                            "\n这是小型迁移。查过团队名册后先把 c.py 的任务交给 Coder，"
                            "让 Coder 本人登记调用函数并交付，Analyst 负责接收提交和收尾。"
                        )
                    config["roles"]["coder"]["prompt"] += (f"\n{common}用 Bash 运行 "
                        "python3 register_upstream.py --role coder <API名列表>；工具返回后可自行查阅 Git 和 API 差异。")
                    settings = Path("/run/team.depbench.yaml")
                    settings.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
                    result = await client.team(f"{base_prompt}\n请由 Coder 在完成前登记依赖。", config=str(settings),
                                               prebuild_team=True, use_worktrees=True, serialize_turns=True,
                                               seat_budget=request["team_seat_budget"], allow_unisolated_shell=True, **options)
            finally:
                watcher.cancel()
                with suppress(asyncio.CancelledError):
                    await watcher
        publisher.finish()
    if compact and isinstance(result.output, dict) and result.output.get("code"):
        path = root / "c.py"
        if not path.is_symlink() and (not path.exists() or path.is_file()):
            path.write_text(result.output["code"], encoding="utf-8")
    events = publisher.events if publisher else []
    payload = dict(status=str(result.status), reason=str(result.reason), tokens=result.tokens,
                   seconds=round(time.monotonic() - began, 3), events=events, output=result.output,
                   failures=result.agent_failures)
    Path(request["output_path"]).write_text(json.dumps(payload, ensure_ascii=False, default=str), encoding="utf-8")


if __name__ == "__main__":
    asyncio.run(main())
