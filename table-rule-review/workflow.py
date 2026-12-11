import ast
import asyncio
from dataclasses import dataclass
from difflib import unified_diff
import json

from opencollab.application.workflow_registry import workflow
from opencollab.application.workflow_collections import WorkflowBudgetExceeded

from cases import CASES_BY_ID, CallPlan, ChangeCase


STRATEGIES = ("late", "file", "symbol", "hybrid")
CONCURRENCY = 2
TOTAL_BUDGET, TIMEOUT = 32_000, 180
CALLER_BUDGET, REVIEWER_BUDGET, REPAIR_BUDGET = 20_000, 6_000, 6_000
REVIEWER_TIMEOUT = 30


def record(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


PLAN = record(function={"type": "string", "minLength": 1, "maxLength": 80},
              strict={"type": "boolean"}, unwrap={"type": "boolean"})
IMPACT = record(verdict={"type": "string", "enum": ["notify", "skip", "uncertain"]},
                reason={"type": "string", "minLength": 1, "maxLength": 300})


def plan_prompt(case: ChangeCase) -> str:
    return (
        f"任务：{case.helper.task}\n"
        f"当前调用模板：\n{case.helper.caller(case.helper.baseline)}\n"
        "提交一个调用方案。function 是要使用的上游函数名；strict 决定是否传入 strict=True；"
        "unwrap 决定是否从上游返回值取出 ['value']。请调用 structured_output 提交方案。"
    )


@dataclass(frozen=True)
class ModuleView:
    functions: dict[str, ast.FunctionDef]
    context: tuple[str, ...]
    has_duplicate_names: bool

    @classmethod
    def parse(cls, source: str):
        body = ast.parse(source).body
        definitions = [node for node in body if isinstance(node, ast.FunctionDef)]
        functions = {node.name: node for node in definitions}
        context = tuple(ast.dump(node) for node in body if not isinstance(node, ast.FunctionDef))
        return cls(functions, context, len(definitions) != len(functions))

    def dependency_tree(self, target: str) -> dict[str, ast.FunctionDef]:
        selected = {}
        pending = [target]
        while pending:
            name = pending.pop()
            if name in selected or name not in self.functions:
                continue
            function = selected[name] = self.functions[name]
            pending.extend(node.id for node in ast.walk(function)
                           if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load))
        return selected

    def has_indirect_calls(self, selected: dict[str, ast.FunctionDef]) -> bool:
        return any(isinstance(node, ast.Call)
                   and (not isinstance(node.func, ast.Name) or node.func.id not in self.functions)
                   for function in selected.values() for node in ast.walk(function))


def patch(before: str, after: str) -> str:
    return "\n".join(unified_diff(before.splitlines(), after.splitlines(), "dependency/v1", "dependency/v2", lineterm=""))


def signature(function: ast.FunctionDef) -> tuple[str, str | None, str | None]:
    returns = ast.dump(function.returns) if function.returns is not None else None
    return ast.dump(function.args), returns, function.type_comment


def notification(source: str, updated: str, arm: str, target: str) -> tuple[str | None, str]:
    if source == updated:
        return None, "unchanged"
    if arm == "late":
        return None, "wait_for_gate"
    if arm == "file":
        return patch(source, updated), "file_changed"
    prior, latest = ModuleView.parse(source), ModuleView.parse(updated)
    # Name rebinding and changes outside the supported function subset need a whole-file review.
    if prior.context != latest.context or prior.has_duplicate_names or latest.has_duplicate_names:
        return patch(source, updated), "module_context_changed"
    if target not in prior.functions or target not in latest.functions:
        return patch(source, updated), "tracked_entry_changed"
    before, after = prior.dependency_tree(target), latest.dependency_tree(target)
    if any(function.decorator_list for view in (prior, latest) for function in view.functions.values()):
        return patch(source, updated), "decorator_requires_full_diff"
    if prior.has_indirect_calls(before) or latest.has_indirect_calls(after):
        return patch(source, updated), "indirect_call_requires_full_diff"
    changed = sorted(name for name in before.keys() | after.keys()
                     if name not in before or name not in after or ast.dump(before[name]) != ast.dump(after[name]))
    if not changed:
        return None, "no_tracked_function_changed"
    diff = patch("\n\n".join(ast.unparse(before[n]) for n in changed if n in before),
                 "\n\n".join(ast.unparse(after[n]) for n in changed if n in after))
    if any(signature(before[n]) != signature(after[n]) for n in before.keys() & after.keys()):
        return diff, "tracked_signature_changed"
    if before.keys() != after.keys():
        return diff, "tracked_dependencies_changed"
    return diff, "tracked_function_changed"


async def review_impact(ctx, case: ChangeCase, draft: CallPlan, diff: str) -> dict:
    """Suppress a notice only after a structured, reasoned reviewer decision."""
    prompt = (
        f"请判断下面的 Python 变更是否影响现有调用方。调用方要求：{case.helper.task}\n"
        "请判断是否需要告知下游开发者这项变更。"
        "如果原有调用受影响或调用方行为发生变化，选择 notify。"
        "只有确认调用方仍满足预期行为时，才选择 skip。证据不足时，选择 uncertain。"
        "请给出具体理由，并调用 structured_output 提交结果。\n\n"
        f"当前调用方草稿：\n{case.helper.caller(draft)}\n原版依赖模块：\n{case.before}\n"
        f"依赖代码差异：\n{diff or '（无文本变更）'}"
    )
    return await request_impact_review(ctx, prompt)


async def request_impact_review(ctx, prompt: str) -> dict:
    try:
        decision = await ctx.agent(prompt, schema=IMPACT, label="impact_review",
                                   budget=REVIEWER_BUDGET, timeout=REVIEWER_TIMEOUT)
    except WorkflowBudgetExceeded:
        return {"verdict": "uncertain", "reason": "Review token budget unavailable", "fallback": True}
    reason = decision.get("reason") if isinstance(decision, dict) else None
    if not isinstance(reason, str) or not reason.strip() or decision.get("verdict") not in ("notify", "skip", "uncertain"):
        return {"verdict": "uncertain", "reason": "No usable structured review", "fallback": True}
    return {**decision, "fallback": decision["verdict"] == "uncertain"}


class BeforeWrite:
    """Publish the scripted writer's change while the caller session is active."""

    name = "before_write"
    description = "提交最终方案之前，先用此工具记录调用草稿，再查看工作区返回的信息。"
    parameters = PLAN
    default_timeout = None
    disable_outer_timeout = False

    def __init__(self, case: ChangeCase, arm: str, ctx=None):
        self.case = case
        self.arm = arm
        self.ctx = ctx
        self.event = None
        self._lock = asyncio.Lock()

    def to_openai_schema(self):
        return {"type": "function", "function": {
            "name": self.name, "description": self.description, "parameters": self.parameters,
        }}

    async def execute_with_runtime(self, params, runtime):
        async with self._lock:
            if self.event is None:
                try:
                    draft = self.case.parse_plan(params)
                except ValueError:
                    return json.dumps({"error": "请先提交有效的草稿，再提交最终方案。"}, ensure_ascii=False)
                diff, reason = notification(self.case.before, self.case.after, self.arm, self.case.helper.target)
                review = None
                proposed_diff = diff
                if self.arm == "hybrid" and reason == "tracked_function_changed":
                    review = await review_impact(self.ctx, self.case, draft, diff)
                    if review["verdict"] == "skip":
                        diff = None
                        reason = "reviewer_skipped_notice"
                self.event = {"draft": draft.payload(), "change": diff, "reason": reason, "read_revision": 1,
                              "current_revision": 1 if self.case.before == self.case.after else 2}
                if review is not None:
                    self.event.update(review=review, review_diff=proposed_diff)
        # A withheld notification carries no change status or policy identifier to the model.
        payload = {"message": "草稿已记录。请提交最终方案。"}
        if self.event["change"] is not None:
            payload["change"] = self.event["change"]
        return json.dumps(payload, ensure_ascii=False)


def acceptance(case: ChangeCase, payload: dict) -> dict:
    try:
        plan = case.parse_plan(payload)
    except ValueError as exc:
        return {"passed": False, "error": str(exc)}
    # The source and caller template come from the local fixtures. Model output is validated data.
    scope = {"__builtins__": {"len": len}}
    try:
        exec(compile(case.after, "dependency-current.py", "exec"), scope)
        exec(compile(case.helper.caller(plan), "caller.py", "exec"), scope)
        expected = [value for _, value in case.helper.checks]
        actual = [scope["deliver"](*arguments) for arguments, _ in case.helper.checks]
        passed = all(type(got) is type(wanted) and got == wanted for got, wanted in zip(actual, expected))
        return {"passed": passed, "expected": expected, "actual": actual}
    except (AttributeError, KeyError, NameError, TypeError, ValueError) as exc:
        return {"passed": False, "error": str(exc)}


async def evaluate_reviewer(ctx, case: ChangeCase):
    draft = case.helper.baseline
    await ctx.phase("review")
    review = await review_impact(ctx, case, draft, patch(case.before, case.after))
    gate = acceptance(case, draft.payload())
    expected = "skip" if gate["passed"] else "notify"
    return {"case": case.id, "review": review, "expected": expected, "draft_gate": gate,
            "correct": review["verdict"] == expected}


@workflow(name="dependency-notifications", description="检查代码依赖的变更是否影响调用方草稿。",
          phases=("caller", "review", "verify", "repair"))
async def dependency_workflow(ctx, inputs):
    case = CASES_BY_ID[inputs["case"]]
    arm = inputs.get("arm", "hybrid")
    if arm == "review-only":
        return await evaluate_reviewer(ctx, case)
    if arm not in STRATEGIES:
        raise ValueError(f"Unknown notification policy: {arm}")
    boundary = BeforeWrite(case, arm, ctx)
    await ctx.phase("caller")
    candidate = await ctx.agent(
        plan_prompt(case) + "\n请先调用 before_write 提交草稿，再根据工具返回的信息提交最终方案。\n"
        f"初始依赖模块：\n{case.before}",
        schema=PLAN, label="caller", tools=[boundary], budget=CALLER_BUDGET,
    )
    await ctx.phase("verify")
    result = {"case": case.id, "arm": arm, "gate_attempts": [], "repair_sessions": 0,
              "checkpoint": boundary.event, "requires_revision": case.requires_revision,
              "notified": boundary.event is not None and boundary.event["change"] is not None}
    if boundary.event is None:
        return {**result, "passed": False, "reason": "Caller did not reach the draft checkpoint"}
    if candidate is None:
        return {**result, "passed": False, "reason": "Caller did not submit a structured plan"}
    check = acceptance(case, candidate)
    revision = boundary.event["current_revision"]
    result["gate_attempts"].append({"plan": candidate, "verified_revision": revision, **check})
    if not check["passed"]:
        await ctx.phase("repair")
        result["repair_sessions"] = 1
        repaired = await ctx.agent(
            plan_prompt(case) + f"\n最新版依赖模块：\n{case.after}\n上一版调用方案：{json.dumps(candidate)}\n"
            f"调用方未通过验收：{json.dumps(check)}。请修订一次。",
            schema=PLAN, label="repair", budget=REPAIR_BUDGET,
        )
        check = acceptance(case, repaired)
        result["gate_attempts"].append({"plan": repaired, "verified_revision": revision, **check})
        candidate = repaired
    return {**result, "passed": check["passed"],
            "caller": case.helper.caller(case.parse_plan(candidate)) if check["passed"] else None}
