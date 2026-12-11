"""Publish B's update while C is waiting in a tool call in its original session."""

import asyncio
import ast
import json
import subprocess
from pathlib import Path

from opencollab.application.workflow_collections import WorkflowBudgetExceeded
from opencollab.application.workflow_registry import workflow

from three_file import CODE, C_TASK, RULES, draft_probe_failures, draft_probe_inputs
from workflow import ModuleView, patch, record


RENAME_TRAILER = "OpenCollab-Rename"


def function_changes(before: str, after: str) -> dict[str, dict[str, str]]:
    old, new = ModuleView.parse(before), ModuleView.parse(after)
    if old.has_duplicate_names or new.has_duplicate_names:
        raise ValueError("Cannot identify a single definition for each function")
    changes = {}
    for name in sorted(old.functions.keys() | new.functions.keys()):
        prior, current = old.functions.get(name), new.functions.get(name)
        old_definition = ast.dump(prior) if prior is not None else None
        new_definition = ast.dump(current) if current is not None else None
        if old_definition != new_definition:
            changes[name] = {
                "kind": "added" if prior is None else "removed" if current is None else "modified",
                "diff": patch(ast.unparse(prior) if prior is not None else "",
                              ast.unparse(current) if current is not None else ""),
            }
    return changes


def changed_function_diffs(before: str, after: str, functions: list[str]) -> dict[str, str]:
    return {name: change["diff"] for name, change in function_changes(before, after).items() if name in functions}


def commit_function_changes(root: Path, commit: str) -> dict[str, dict[str, dict[str, str]]]:
    def git(*args):
        return subprocess.check_output(["git", *args], cwd=root).decode("utf-8")

    parent = f"{commit}^"
    fields = git("diff", "--name-status", "--no-renames", "-z", parent, commit).removesuffix("\0").split("\0")
    changes = {}
    for status, path in zip(fields[::2], fields[1::2]):
        if Path(path).suffix == ".py":
            before = "" if status == "A" else git("show", f"{parent}:{path}")
            after = "" if status == "D" else git("show", f"{commit}:{path}")
            changes[path] = function_changes(before, after)
    return changes


def related_renames(root: Path, commit: str, changes: dict, functions: list[str]) -> dict:
    lines = subprocess.check_output(
        ["git", "show", "-s", f"--format=%(trailers:key={RENAME_TRAILER},valueonly,unfold)", commit],
        cwd=root, text=True, encoding="utf-8",
    ).splitlines()
    declared = {}
    for line in lines:
        old_name, _, new_name = line.strip().partition(" -> ")
        if old_name in functions and new_name.isidentifier():
            declared.setdefault(old_name, set()).add(new_name)
    renames = {}
    for old_name, names in sorted(declared.items()):
        if len(names) == 1 and changes[old_name]["kind"] == "removed":
            new_name, = names
            addition = changes.get(new_name)
            if addition and addition["kind"] == "added":
                renames[old_name] = {"new_name": new_name, "diff": addition["diff"]}
    return renames


def publish_update(root: Path, upstream: str, b_source: str, *, rename_pairs=()) -> str:
    """Commit the fixture update as B without including pending C edits."""
    trailers = [arg for old_name, new_name in rename_pairs
                for arg in ("--trailer", f"{RENAME_TRAILER}: {old_name} -> {new_name}")]
    for name, code in (("a.py", upstream), ("b.py", b_source)):
        path = root / name
        if path.is_symlink() or (path.exists() and not path.is_file()):
            raise ValueError(f"Unexpected upstream path: {name}")
        path.write_text(code, encoding="utf-8")
    subprocess.run(["git", "add", "--", "a.py", "b.py"], cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "-c", "user.name=B", "-c", "user.email=b@example.invalid", "commit",
                    "--author=B <b@example.invalid>", "--allow-empty", "--only", "-qm", "B publishes upstream update",
                    *trailers, "--", "a.py", "b.py"],
                   cwd=root, check=True, capture_output=True)
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()


class WritingCheckpoint:
    name = "register_upstream_calls"
    description = "在 c.py 写作过程中登记当前已决定调用的 a.py 函数名。工具返回后继续写。"
    parameters = record(functions={"type": "array", "items": {"type": "string"}, "maxItems": 24})
    default_timeout = None
    disable_outer_timeout = False

    def __init__(self, root: Path, publish):
        self.root = root
        self.publish = publish
        self.registration = asyncio.get_running_loop().create_future()
        self.reply = asyncio.get_running_loop().create_future()
        self.events = []
        self.commit = None
        self.file_changes = {}
        self.changes = {}
        self.renames = {}

    def to_openai_schema(self):
        return {"type": "function", "function": {"name": self.name, "description": self.description,
                                                "parameters": self.parameters}}

    async def execute_with_runtime(self, params, runtime):
        functions = params["functions"]
        if not isinstance(functions, list) or any(not isinstance(name, str) for name in functions):
            return "functions 必须是函数名列表。"
        if not self.registration.done():
            functions = sorted(set(functions))
            self.events.append({"event": "c_registered_calls", "functions": functions})
            self.registration.set_result(functions)
        return await asyncio.shield(self.reply)

    async def publish_at_checkpoint(self):
        functions = await self.registration
        self.commit = await asyncio.to_thread(self.publish)
        self.events.append({"event": "b_published", "commit": self.commit, "c_active": functions is not None})
        self.file_changes = await asyncio.to_thread(commit_function_changes, self.root, self.commit)
        if functions is not None:
            upstream_changes = self.file_changes.get("a.py", {})
            self.changes = {name: item["diff"] for name, item in upstream_changes.items() if name in functions}
            if self.changes:
                self.renames = await asyncio.to_thread(
                    related_renames, self.root, self.commit, upstream_changes, list(self.changes),
                )
            self.events.append({"event": "notice_decided", "functions": list(self.changes)})
        reply = {"message": "继续完成 c.py。"}
        if self.changes:
            reply["changed_functions"] = self.changes
        if self.renames:
            reply["message"] = ("按 renamed_functions 中的 new_name 更新旧函数的导入和调用。"
                                "旧版的调用要求用于登记；按新定义调整计算，保持 produce_c 的原约定。")
            reply["renamed_functions"] = self.renames
            self.events.append({"event": "rename_notified", "functions": {
                old: item["new_name"] for old, item in self.renames.items()
            }})
        self.reply.set_result(json.dumps(reply, ensure_ascii=False))


def public_verification(before, latest, draft):
    probes = draft_probe_inputs(before, latest)
    failures = (draft_probe_failures(latest, draft, probes, require_helper_result=True) if draft.strip()
                else [{"error": "本轮没有交出可验收的 c.py。"}])
    return {"initial_code": draft, "probes": probes, "initial_failures": failures,
            "final_failures": failures, "repair_attempted": False, "repair_tokens": 0}


def c_repair_prompt(before, draft, failures, upstream_context, *, role="C"):
    return (
        f"{RULES}\n{C_TASK}\n"
        f"你是 {role}。这是你唯一的一次修订。请根据公开验收失败修好上一稿，并用 structured_output 提交完整的 c.py。"
        "对异常边界和默认参数维持原契约。每条返回路径都要用共享助手的实际返回值计算结果；"
        "按需要调整助手参数，或对它的返回值做补偿。仅调用后丢弃结果或直接写死目标值都不通过。\n"
        f"上一次提交的 c.py：\n{draft}\n"
        f"B 更新前的 a.py：\n{before}\n"
        f"{upstream_context}\n"
        f"用 B 提交后的 a.py 运行公开验收得到的失败结果：\n{json.dumps(failures, ensure_ascii=False)}"
    )


async def verify_and_repair(ctx, checkpoint, before, draft):
    latest = (await asyncio.to_thread(
        subprocess.check_output, ["git", "show", f"{checkpoint.commit}:a.py"], cwd=checkpoint.root,
    )).decode("utf-8")
    verification = public_verification(before, latest, draft)
    failures = verification["initial_failures"]
    checkpoint.events.append({"event": "c_verified", "passed": not failures})
    if not failures:
        return draft, verification

    prompt = c_repair_prompt(before, draft, failures, f"之前收到的函数变更通知：\n{checkpoint.reply.result()}")
    tokens_before = ctx.tokens_spent()
    verification["repair_attempted"] = True
    checkpoint.events.append({"event": "c_repair_started"})
    try:
        result = await ctx.agent(prompt, schema=CODE, label="live-c-repair", tools=[], thinking=False)
    except WorkflowBudgetExceeded:
        result = None
        checkpoint.events.append({"event": "c_repair_budget_exhausted"})
    verification["repair_tokens"] = ctx.tokens_spent() - tokens_before
    repaired = (result or {}).get("code")
    if repaired:
        verification["final_failures"] = draft_probe_failures(latest, repaired, verification["probes"], require_helper_result=True)
    checkpoint.events.append({"event": "c_repair_finished", "submitted": bool(repaired),
                              "passed": not verification["final_failures"]})
    return repaired or draft, verification


@workflow(name="live-dependency-notification")
async def live_dependency(ctx, inputs):
    root = Path(inputs["workspace"])
    before, after = inputs["old_a"], inputs["new_a"]
    c_path = root / "c.py"
    initial_c = c_path.read_text(encoding="utf-8") if c_path.is_file() else ""
    checkpoint = WritingCheckpoint(root, lambda: publish_update(
        root, after, inputs["new_b"], rename_pairs=inputs.get("rename_pairs", ()),
    ))
    checkpoint.events.append({"event": "c_started"})

    async def write_c():
        try:
            return await ctx.agent(
                f"{RULES}\n{C_TASK}\n"
                f"你正在根据旧版 a.py 写 c.py。{inputs['starting_intent']}\n"
                "在写完前先决定调用哪些助手，用 register_upstream_calls 登记函数名；这一步只提交函数名。"
                "工具返回后，同一个会话继续完成 c.py，并用 structured_output 提交完整源码。"
                "如果收到某个助手的差异，根据任务约定决定要不要调整调用。"
                "共享助手的返回值要参与每条返回路径的计算，已有正确行为应保留。\n"
                f"开始写作时的 a.py：\n{before}",
                schema=CODE, label="live-c", tools=[checkpoint], thinking=False,
            )
        finally:
            if not checkpoint.registration.done():
                checkpoint.registration.set_result(None)

    async with asyncio.TaskGroup() as group:
        c_task = group.create_task(write_c())
        group.create_task(checkpoint.publish_at_checkpoint())
    result = c_task.result() or {}
    delivered = result.get("code")
    checkpoint.events.append({"event": "c_finished", "submitted": bool(delivered)})
    verification = None
    c_changes = {}
    if delivered:
        delivered, verification = await verify_and_repair(ctx, checkpoint, before, delivered)
        try:
            c_changes["c.py"] = function_changes(initial_c, delivered)
        except (SyntaxError, ValueError) as error:
            checkpoint.events.append({"event": "function_audit_failed", "file": "c.py", "error": str(error)})
    return {"code": delivered, "commit": checkpoint.commit, "events": checkpoint.events,
            "notified": bool(checkpoint.changes), "changed_functions": list(checkpoint.changes),
            "renamed_functions": {old: item["new_name"] for old, item in checkpoint.renames.items()},
            "b_function_changes": checkpoint.file_changes, "c_function_changes": c_changes,
            "verification": verification,
            "registered": checkpoint.registration.result() is not None}
