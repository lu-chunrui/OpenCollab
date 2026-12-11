"""OpenCollab experiment for a second upstream edit while C is drafting."""

import argparse
import ast
import asyncio
from inspect import Parameter, signature
import json
from pathlib import Path
import platform
from statistics import median
from time import perf_counter
from types import ModuleType, SimpleNamespace

from opencollab import __version__ as opencollab_version
from opencollab.application.workflow import WorkflowContext
from opencollab.application.workflow_registry import workflow

from three_file_cases import A_V2, CASES, DATASET, OLD_A, SAMPLES, Case
from workflow import CONCURRENCY, TIMEOUT, TOTAL_BUDGET, ModuleView, notification, patch, record, request_impact_review


POLICIES = ("late", "always", "impact")
BENCHMARK_POLICIES = ("single", "always", "impact", "draft-impact")
VERIFIED_DRAFT_POLICY = "draft-impact-verified"
CONTEXT_DRAFT_POLICY = "draft-impact-verified-context"
CONTEXT_EXPLICIT_PROMPT_POLICY = "draft-impact-verified-context-explicit"
PRECHECK_GATED_DRAFT_POLICY = "draft-impact-verified-context-explicit-gated"
EXPLICIT_DRAFT_POLICIES = (CONTEXT_EXPLICIT_PROMPT_POLICY, PRECHECK_GATED_DRAFT_POLICY)
CONTEXT_DRAFT_POLICIES = (CONTEXT_DRAFT_POLICY, *EXPLICIT_DRAFT_POLICIES)
VERIFIED_DRAFT_POLICIES = (VERIFIED_DRAFT_POLICY, *CONTEXT_DRAFT_POLICIES)
BENCHMARK_CASES = ("b-only", "required-keyword", "edge-behavior-minus-two",
                   "branch-equivalent-negative", "dual-dependency-uplift")
HELPERS = {"read_value", "read_current", "bump"}
RULES = (
    "只提交 Python 源码，不要用 Markdown 代码块。只用简短的函数、赋值、条件、返回、"
    "简单整数加减和字典下标。不要添加注解、文档字符串或循环。"
    "上游助手的定义只放在 a.py。b.py 和 c.py 必须用 from a import 助手名（无别名）直接导入并调用助手，"
    "并分别只定义 produce_b(value) 或 produce_c(value)。不能使用 import a 或其他导入。"
)
CODE_FIELD = {"type": "string", "minLength": 1, "maxLength": 2400}
CODE = record(code=CODE_FIELD)
B_CODE = record(code=CODE_FIELD, a_patch={"type": "string", "maxLength": 2400})
SINGLE_CODE = record(a_v2=CODE_FIELD, a_latest=CODE_FIELD, b=CODE_FIELD, c=CODE_FIELD)
A_TASK = "把 read_value(value) 更新为返回 value + 10，把 bump(value) 更新为返回 value + 1。"
C_TASK = "produce_c(value) 必须调用 a.py 中的共享助手，并返回整数 value + 10。"
CHECK_ERRORS = (SyntaxError, AttributeError, ImportError, NameError, TypeError, ValueError, KeyError)


# The evaluator accepts a small, bounded Python subset for these arithmetic tasks.
# The only permitted cross-file import resolves to the checked a.py module.
NODES = (
    ast.Module, ast.FunctionDef, ast.arguments, ast.arg, ast.ImportFrom, ast.alias, ast.Assign,
    ast.Return, ast.If, ast.IfExp, ast.Compare, ast.Lt, ast.LtE, ast.Gt, ast.GtE, ast.Eq, ast.NotEq,
    ast.BoolOp, ast.And, ast.Or, ast.UnaryOp, ast.USub, ast.UAdd, ast.Not, ast.Name, ast.Load,
    ast.Store, ast.BinOp, ast.Add, ast.Sub, ast.Constant, ast.Dict, ast.Subscript, ast.Call, ast.keyword,
)


def load_source(source: str, role: str, upstream: ModuleType | None = None) -> ModuleType:
    if not isinstance(source, str) or not 0 < len(source) <= 2400:
        raise ValueError(f"{role}.py 缺少有效源码")
    tree = ast.parse(source)
    names = {item.name for item in tree.body if isinstance(item, ast.FunctionDef)}
    if role == "a":
        if not names or not names <= HELPERS or not all(isinstance(item, ast.FunctionDef) for item in tree.body):
            raise ValueError("a.py 只能定义指定的上游函数")
    else:
        if names != {f"produce_{role}"} or not all(isinstance(item, (ast.FunctionDef, ast.ImportFrom)) for item in tree.body):
            raise ValueError(f"{role}.py 只能导入上游助手并定义 produce_{role}")
    imports: set[str] = set()
    for child in tree.body:
        if isinstance(child, ast.ImportFrom):
            if child.module != "a" or child.level or any(item.asname or item.name not in HELPERS for item in child.names):
                raise ValueError("只允许从 a 导入指定助手，且不使用别名")
            imports.update(item.name for item in child.names)
        elif child.decorator_list:
            raise ValueError("此实验不接受装饰器")
    nodes = list(ast.walk(tree))
    if len(nodes) > 180 or any(not isinstance(node, NODES) for node in nodes):
        raise ValueError("源码超出实验支持的 Python 子集")
    if any(isinstance(node, ast.FunctionDef) and node not in tree.body for node in nodes):
        raise ValueError("只允许顶层函数")
    if role != "a" and not any(isinstance(node, ast.Call) for node in nodes):
        raise ValueError(f"produce_{role} 必须调用 a.py 的助手")
    string_keys = {id(key) for node in nodes if isinstance(node, ast.Dict) for key in node.keys}
    string_keys.update(id(node.slice) for node in nodes if isinstance(node, ast.Subscript))
    for node in nodes:
        if isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name) or node.func.id not in imports):
            raise ValueError("只允许调用显式导入的上游助手")
        if isinstance(node, (ast.Name, ast.arg)):
            name = node.id if isinstance(node, ast.Name) else node.arg
            if name.startswith("_") or isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store) and name in imports:
                raise ValueError("不允许访问私有名称或覆盖上游导入")
        if isinstance(node, ast.Constant):
            value = node.value
            if type(value) is str:
                if id(node) not in string_keys or value not in ("base", "reserved"):
                    raise ValueError("字符串限于指定的字典键")
            elif type(value) not in (int, bool) or abs(value) > 10000:
                raise ValueError("只允许小整数和布尔值")

    def import_a(name, globals=None, locals=None, fromlist=(), level=0):
        if name != "a" or upstream is None or level:
            raise ImportError(name)
        if any(not hasattr(upstream, item) for item in fromlist):
            raise ImportError(f"a.py 缺少：{', '.join(item for item in fromlist if not hasattr(upstream, item))}")
        return upstream

    module = ModuleType(role)
    module.__dict__["__builtins__"] = {"__import__": import_a}
    exec(compile(tree, f"{role}.py", "exec"), module.__dict__)
    return module


def check(upstream: str, source: str, role: str, increment: int, *, samples=SAMPLES) -> dict:
    expected = [value + increment for value in samples]
    try:
        a = load_source(upstream, "a")
        if role == "a":
            actual = [a.read_value(value) for value in samples]
            bump_ok = [a.bump(value) for value in samples] == [value + 1 for value in samples]
        else:
            produce = getattr(load_source(source, role, a), f"produce_{role}")
            actual = [produce(value) for value in samples]
            bump_ok = True
        passed = bump_ok and all(type(value) is int and value == wanted for value, wanted in zip(actual, expected))
        observed = [value if type(value) is int else f"<返回类型 {type(value).__name__}>" for value in actual]
        return {"passed": passed, "actual": observed, "expected": expected}
    except CHECK_ERRORS as error:
        return {"passed": False, "error": str(error)}


def helper_outputs(function, parameters, use_defaults):
    results = []
    for value in SAMPLES:
        for option in (-3, 17) if len(parameters) > 1 else (0,):
            positional, keywords = [], {}
            for parameter in parameters.values():
                if use_defaults and parameter.default is not Parameter.empty:
                    continue
                argument = value if parameter.name == "value" else option
                if parameter.kind is Parameter.KEYWORD_ONLY:
                    keywords[parameter.name] = argument
                else:
                    positional.append(argument)
            result = function(*positional, **keywords)
            results.append((type(result), result))
    return results


def check_update(case, initial, latest):
    """Confirm that B actually produced the case's intended upstream change."""
    if bool(case.v3) != (initial != latest):
        return {"passed": False, "error": "a.py 更新状态与题目不符"}
    try:
        actual = load_source(latest, "a")
        expected = load_source(case.v3 or A_V2, "a")
        names = {name for name in HELPERS if hasattr(expected, name)}
        if names != {name for name in HELPERS if hasattr(actual, name)}:
            return {"passed": False, "error": "a.py 导出的助手与题目不符"}
        for name in sorted(names):
            wanted, got = getattr(expected, name), getattr(actual, name)
            parameters = signature(wanted).parameters
            if signature(wanted) != signature(got):
                return {"passed": False, "error": f"{name} 的签名与题目不符"}
            modes = (False, True) if any(p.default is not Parameter.empty for p in parameters.values()) else (False,)
            if any(helper_outputs(got, parameters, defaults) != helper_outputs(wanted, parameters, defaults)
                   for defaults in modes):
                return {"passed": False, "error": f"{name} 的行为与题目不符"}
        if case.family in {"equivalent", "branch-equivalent"} and not notification(initial, latest, "symbol", "read_value")[0]:
            return {"passed": False, "error": "题目要求改写 read_value 的函数体"}
        return {"passed": True}
    except CHECK_ERRORS as error:
        return {"passed": False, "error": str(error)}


def draft_targets(tree: ast.Module) -> list[str]:
    imported = {item.name for node in tree.body if isinstance(node, ast.ImportFrom)
                and node.module == "a" and not node.level for item in node.names
                if item.name in HELPERS and item.asname is None}
    return sorted({node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call)
                   and isinstance(node.func, ast.Name) and node.func.id in imported})


def draft_notification(initial, latest, draft):
    if initial == latest:
        return None, "unchanged", []
    try:
        targets = draft_targets(ast.parse(draft))
    except SyntaxError:
        return patch(initial, latest), "draft_cannot_be_parsed", []
    if not targets:
        return patch(initial, latest), "draft_dependencies_unknown", []
    changes = []
    reasons = []
    for target in targets:
        diff, reason = notification(initial, latest, "symbol", target)
        if diff and diff not in changes:
            changes.append(diff)
            reasons.append(reason)
    if len(changes) == 1:
        return changes[0], reasons[0], targets
    if changes:
        return patch(initial, latest), "multiple_draft_dependencies_changed", targets
    return None, "no_draft_dependency_changed", targets


def unchanged_helper_context(initial: str, latest: str, draft: str) -> dict[str, str]:
    try:
        targets = draft_targets(ast.parse(draft))
        before, after = ModuleView.parse(initial), ModuleView.parse(latest)
    except SyntaxError:
        return {}
    if before.has_duplicate_names or after.has_duplicate_names:
        return {}
    relevant = {name: node for target in targets for name, node in after.dependency_tree(target).items()}
    return {
        name: ast.unparse(node)
        for name, node in sorted(relevant.items())
        if name in before.functions and ast.dump(before.functions[name]) == ast.dump(node)
    }


def draft_probe_inputs(initial: str, latest: str) -> tuple[int, ...]:
    """Use public smoke inputs and integer comparison boundaries in changed helpers."""
    samples = {-11, 0, 11}
    before = {node.name: node for node in ast.parse(initial).body if isinstance(node, ast.FunctionDef)}
    after = {node.name: node for node in ast.parse(latest).body if isinstance(node, ast.FunctionDef)}
    for name in before.keys() | after.keys():
        old, new = before.get(name), after.get(name)
        if old is not None and new is not None and ast.dump(old) == ast.dump(new):
            continue
        for function in (old, new):
            if function is None:
                continue
            for comparison in (node for node in ast.walk(function) if isinstance(node, ast.Compare)):
                operands = (comparison.left, *comparison.comparators)
                for left, right in zip(operands, operands[1:]):
                    if isinstance(right, ast.Name) and right.id == "value":
                        left, right = right, left
                    if not isinstance(left, ast.Name) or left.id != "value":
                        continue
                    if isinstance(right, ast.UnaryOp) and isinstance(right.op, (ast.UAdd, ast.USub)):
                        sign = -1 if isinstance(right.op, ast.USub) else 1
                        right = right.operand
                    else:
                        sign = 1
                    if isinstance(right, ast.Constant) and type(right.value) is int:
                        boundary = sign * right.value
                        samples.update((boundary - 1, boundary, boundary + 1))
    return tuple(sorted(samples))


def inputs_independent_of_helper_result(upstream: str, source: str, probes: tuple[int, ...]) -> list[int]:
    """Find public inputs whose output survives changes to every called helper result."""
    module = load_source(upstream, "a")
    independent = set(probes)
    for target in draft_targets(ast.parse(source)):
        original = getattr(module, target)

        def shifted(*args, **kwargs):
            result = original(*args, **kwargs)
            if type(result) is int:
                return result + 1
            if type(result) is dict:
                return {key: val + 1 if type(val) is int else val for key, val in result.items()}
            return result

        setattr(module, target, shifted)
        try:
            produce = load_source(source, "c", module).produce_c
            for value in tuple(independent):
                try:
                    observed = produce(value)
                except CHECK_ERRORS:
                    continue
                if type(observed) is int and observed != value + 10:
                    independent.remove(value)
        finally:
            setattr(module, target, original)
        if not independent:
            break
    return sorted(independent)


def draft_probe_failures(upstream: str, source: str, probes: tuple[int, ...], *, require_helper_result=False) -> list[dict]:
    failures = []
    for value in probes:
        result = check(upstream, source, "c", 10, samples=(value,))
        if not result["passed"]:
            failure = {"input": value, "expected": value + 10}
            if "error" in result:
                failure["error"] = result["error"]
            else:
                failure["actual"] = result["actual"][0]
            failures.append(failure)
    if require_helper_result and probes and not failures:
        independent = inputs_independent_of_helper_result(upstream, source, probes)
        if independent:
            failures.append({
                "inputs": independent,
                "error": "改变共享助手的返回值后，这些输入的 produce_c 返回值仍相同。请在对应的返回分支使用助手的计算结果。",
            })
    return failures


@workflow(name="three-file-single-agent")
async def single_agent(ctx, inputs):
    case = CASES[inputs["case"]]
    await ctx.phase("single-agent")
    answer = await ctx.agent(
        f"{RULES}\n你负责整个三文件任务，按以下顺序处理。\n"
        f"先把初始 a.py 更新为 a_v2：{A_TASK}\n"
        f"然后根据 a_v2 完成 B 的任务：{case.task}\n"
        f"最后根据 B 提交后的 a_latest 完成 C：{C_TASK}\n"
        "用 structured_output 提交 a_v2（A 的完整 a.py）、a_latest（B 提交后的完整 a.py，"
        "无二次更新时内容与 a_v2 相同）、b（完整 b.py）、c（完整 c.py）。\n"
        f"初始 a.py：\n{OLD_A}",
        schema=SINGLE_CODE, label="single", thinking=False, budget=TOTAL_BUDGET,
    )
    payload = answer or {}
    initial, latest = payload.get("a_v2", ""), payload.get("a_latest", "")
    b, c = payload.get("b", ""), payload.get("c", "")
    gates = {"a_check": check(initial, "", "a", 10), "a_latest_check": check_update(case, initial, latest),
             "b_check": check(latest, b, "b", case.expected_increment), "c_check": check(latest, c, "c", 10)}
    return {
        "status": "complete", "passed": all(gate["passed"] for gate in gates.values()), **gates,
        "files": {"a.v1.py": OLD_A, "a.v2.py": initial, "a.py": latest, "b.py": b, "c.py": c},
    }


@workflow(name="three-file-checkpoint-prepare")
async def prepare(ctx, inputs):
    case = CASES[inputs["case"]]
    await ctx.phase("a-v2")
    answer = await ctx.agent(
        f"{RULES}\n你负责 a.py。{A_TASK}用 structured_output 提交完整源码。\n旧版本：\n{OLD_A}",
        schema=CODE, label="a", thinking=False, budget=5000,
    )
    a_v2 = (answer or {}).get("code", "")
    a_check = check(a_v2, "", "a", 10)
    files = {"a.v1.py": OLD_A, "a.v2.py": a_v2}
    events = [{"event": "a_v2_written", "role": "a", "revision": 2}]
    if not a_check["passed"]:
        return {"status": "setup_failed", "a_check": a_check, "files": files, "events": events}

    await ctx.phase("b-and-c")
    async def make_b():
        result = await ctx.agent(
            f"{RULES}\n你负责 b.py。{case.task}\n"
            "用 structured_output 提交两个独立文件。code 只填 b.py 的导入和 produce_b。"
            "a_patch 只填更新后的完整 a.py，保留题目要求保留的助手。无需更新 a.py 时，a_patch 填空字符串。"
            f"\n你读到的是 a.py v2：\n{a_v2}",
            schema=B_CODE, label="b", thinking=False, budget=6000,
        )
        events.append({"event": "b_finished", "role": "b", "read_revision": 2})
        if result and result.get("a_patch") and result["a_patch"] != a_v2:
            events.append({"event": "a_v3_proposed", "role": "b", "revision": 3})
        return result

    async def make_c():
        result = await ctx.agent(
            f"{RULES}\n你负责 c.py。{C_TASK} {case.c_draft_task} "
            "现在只提交草稿，用 structured_output 提交 code。\n"
            f"你读到的是 a.py v2：\n{a_v2}",
            schema=CODE, label="c", thinking=False, budget=5000,
        )
        events.append({"event": "c_draft_written", "role": "c", "read_revision": 2})
        return result

    b, c = await ctx.parallel([make_b, make_c])
    b_source = (b or {}).get("code", "")
    proposed = (b or {}).get("a_patch", "")
    a_latest = proposed or a_v2
    c_draft = (c or {}).get("code", "")
    revision = 3 if a_latest != a_v2 else 2
    files.update({"a.py": a_latest, "b.py": b_source, "c.draft.py": c_draft})
    if revision == 3:
        events.append({"event": "a_v3_applied_before_c_commit", "role": "b", "revision": 3})
    events.append({"event": "a_version_at_c_checkpoint", "revision": revision})
    setup = {
        "status": "ready", "files": files, "revision": revision, "events": events,
        "a_check": a_check, "b_check": check(a_latest, b_source, "b", case.expected_increment),
        "c_on_v2": check(a_v2, c_draft, "c", 10), "c_on_latest": check(a_latest, c_draft, "c", 10),
    }
    if inputs.get("verify_update"):
        setup["a_latest_check"] = check_update(case, a_v2, a_latest)
    return setup


@workflow(name="three-file-checkpoint-compare")
async def apply_policy(ctx, inputs):
    setup, policy = inputs["setup"], inputs["policy"]
    await ctx.phase("c-checkpoint")
    if setup["status"] != "ready":
        return {"passed": False, "status": "setup_failed", "files": setup["files"], "notified": False, "revisions": 0}

    files = dict(setup["files"])
    initial, latest, draft = files["a.v2.py"], files["a.py"], files["c.draft.py"]
    targets = []
    if policy == "impact":
        diff, reason = notification(initial, latest, "symbol", "read_value")
        targets = ["read_value"]
    elif policy == "draft-impact" or policy in VERIFIED_DRAFT_POLICIES:
        diff, reason, targets = draft_notification(initial, latest, draft)
    elif policy == "always" and initial != latest:
        diff, reason = patch(initial, latest), "file_changed"
    else:
        diff, reason = None, "unchanged" if initial == latest else "commit_without_notice"
    verified = policy in VERIFIED_DRAFT_POLICIES
    add_helper_context = policy in CONTEXT_DRAFT_POLICIES
    gate_on_precheck = policy == PRECHECK_GATED_DRAFT_POLICY
    probes = draft_probe_inputs(initial, latest) if verified else ()
    draft_failures = draft_probe_failures(latest, draft, probes, require_helper_result=add_helper_context)
    should_revise = bool(draft_failures) or (bool(diff) and not gate_on_precheck)
    review = None
    if gate_on_precheck and not should_revise:
        if diff:
            helpers = unchanged_helper_context(initial, latest, draft)
            review_prompt = (
                f"你负责审查上游变化是否影响现有的 c.py 草稿。{C_TASK}\n"
                "草稿已经通过程序的公开检查。请审查其他输入是否仍可能出错，只提交判定和理由。"
                "如果确认行为仍符合要求，返回 skip。发现具体受影响的输入或行为，返回 notify 并写明原因。"
                "证据不足时返回 uncertain。\n"
                f"公开检查通过的输入：{list(probes)}\n草稿：\n{draft}\n相关上游差异：\n{diff}"
            )
            if helpers:
                review_prompt += "\n草稿依赖的未改动助手：\n" + "\n\n".join(helpers.values())
            review = await request_impact_review(ctx, review_prompt)
            should_revise = review["verdict"] != "skip"
            reason = {"notify": "reviewer_requested_revision", "skip": "reviewer_confirmed_compatible_draft",
                      "uncertain": "reviewer_uncertain"}[review["verdict"]]
        else:
            reason = "draft_passed_latest_public_checks"
    final = draft
    revisions = 0
    first_helpers = {}
    retry_helpers = {}
    if should_revise:
        change_context = diff if diff or not gate_on_precheck else "未定位到相关函数的差异，请根据草稿检查结果修订。"
        prompt = (f"{RULES}\n你负责 c.py。{C_TASK}"
                  f"根据差异审查草稿，必要时更新。用 structured_output 提交完整 c.py。\n草稿：\n{draft}\n"
                  f"上游变更：\n{change_context}")
        if verified:
            prompt += (
                f"\n从上游变更生成的公开检查输入：{list(probes)}。"
                f"\n草稿检查的失败结果：{json.dumps(draft_failures, ensure_ascii=False)}。"
                "\n修订必须保持任务要求对所有输入的行为。"
            )
        if review is not None:
            prompt += f"\n依赖变更审查结果：{review['reason']}。"
        if policy in EXPLICIT_DRAFT_POLICIES:
            prompt += (
                "\n共享助手的返回值必须参与 produce_c 的返回值计算。"
                "在 return 表达式中直接使用助手的结果，或先把结果赋给变量，再用它计算返回值。"
                "每条返回路径、包括受上游变更影响的分支，都必须从助手的返回值计算结果。"
                "在受影响的分支对该返回值做必要的补偿。不要只调用或比较助手结果，再返回独立计算的值。"
            )
        if add_helper_context:
            first_helpers = unchanged_helper_context(initial, latest, draft)
            if first_helpers:
                prompt += "\n新版 a.py 中草稿会用到、定义未改动的助手：\n" + "\n\n".join(first_helpers.values())
        result = await ctx.agent(
            prompt,
            schema=CODE, label="c_revise", thinking=False, budget=7000,
        )
        final = (result or {}).get("code", "")
        revisions = 1
    first_failures = (draft_probe_failures(latest, final, probes, require_helper_result=add_helper_context)
                      if revisions else draft_failures)
    final_failures = first_failures
    if verified and first_failures:
        retry_prompt = (
            f"{prompt}\n第一次提交的 c.py：\n{final}\n"
            f"这份提交在公开检查中失败：{json.dumps(first_failures, ensure_ascii=False)}。"
        )
        if add_helper_context:
            retry_helpers = {name: source for name, source in unchanged_helper_context(initial, latest, final).items()
                             if name not in first_helpers}
            if retry_helpers:
                retry_prompt += "\n第一次提交新增使用、定义未改动的助手：\n" + "\n\n".join(retry_helpers.values())
        result = await ctx.agent(
            retry_prompt + "\n请根据失败结果修订一次，用 structured_output 提交完整 c.py。",
            schema=CODE, label="c_retry", thinking=False, budget=7000,
        )
        final = (result or {}).get("code", final)
        revisions += 1
        final_failures = draft_probe_failures(latest, final, probes, require_helper_result=add_helper_context)
    files["c.py"] = final
    final_check = check(latest, final, "c", 10)
    valid_draft = setup["c_on_v2"]["passed"]
    draft_survives = setup["c_on_latest"]["passed"]
    notice = should_revise if gate_on_precheck else bool(diff)
    return {
        "status": "verification_failed" if final_failures else "complete",
        "files": files, "notified": should_revise, "reason": reason, "diff": diff,
        "tracked_helpers": targets,
        "revisions": revisions, "code_changed": final != draft, "c_check": final_check,
        "passed": not final_failures and final_check["passed"] and setup["b_check"]["passed"]
        and setup.get("a_latest_check", {"passed": True})["passed"],
        "unnecessary_notice": notice and valid_draft and draft_survives,
        "missed_notice": not notice and valid_draft and not draft_survives,
        **({"public_checks": {"inputs": probes, "draft_failures": draft_failures,
                              "first_failures": first_failures, "final_failures": final_failures}}
           if verified else {}),
        **({"repair_context": {"first_helpers": list(first_helpers), "retry_extra_helpers": list(retry_helpers)}}
           if add_helper_context else {}),
        **({"impact_review": review} if review is not None else {}),
    }


class ReplaySession:
    used_tokens = 0

    def __init__(self, case: Case, options):
        self.case = case
        self.label = options["label"]
        self.capture = next(tool for tool in options["tools"] if tool.name == "structured_output")
        self.state = SimpleNamespace(messages=[])

    async def add_user_message(self, prompt):
        self.state.messages.append({"role": "user", "content": prompt})

    async def run_loop(self, cancel_event=None):
        payload = {
            "a": {"code": A_V2}, "b": {"code": self.case.b, "a_patch": self.case.v3},
            "c": {"code": self.case.c_draft}, "c_revise": {"code": self.case.c}, "c_retry": {"code": self.case.c},
            "impact_review": {"verdict": "skip", "reason": "Scripted review for a compatible draft"},
            "single": {"a_v2": A_V2, "a_latest": self.case.v3 or A_V2, "b": self.case.b, "c": self.case.c},
        }[self.label]
        return await self.capture.execute_with_runtime(payload, None)


async def execute(model, case, flow, inputs, *, budget_total=TOTAL_BUDGET, timeout_s=TIMEOUT):
    if model is None:
        factory = SimpleNamespace(build_workflow_session=lambda **options: ReplaySession(case, options))
        ctx = WorkflowContext(factory, budget_total=budget_total, max_concurrency=CONCURRENCY, limit_mode="explicit")
        output = await asyncio.wait_for(flow(ctx, inputs), timeout_s)
        return {"status": "completed", "output": output, "tokens": None, "elapsed_s": None}
    start = perf_counter()
    result = await model.run(flow, inputs, budget_total=budget_total, timeout_s=timeout_s)
    return {**result, "elapsed_s": round(perf_counter() - start, 3)}


def save_sources(path: Path, files: dict):
    path.mkdir(parents=True, exist_ok=False)
    for name, contents in files.items():
        (path / name).write_text(contents, encoding="utf-8")


def summarize(rows: list[dict], policies=POLICIES, *, benchmark=False) -> dict:
    result = {}
    for policy in policies:
        group = [row for row in rows if row["policy"] == policy]
        outcomes = [row["result"]["output"] or {} for row in group]
        ready = [outcome for outcome in outcomes if outcome.get("status") == "complete"]
        timings = [row["result"]["elapsed_s"] for row in group if row["result"]["elapsed_s"] is not None]
        tokens = [row["result"]["tokens"] for row in group if row["result"]["tokens"] is not None]
        result[policy] = {
            "runs": len(group), "complete": len(ready), "passed": sum(o.get("passed", False) for o in ready),
            "notices": sum(o["notified"] for o in ready) if policy != "single" else None,
            "unnecessary_notices": sum(o["unnecessary_notice"] for o in ready) if policy != "single" else None,
            "missed_notices": sum(o["missed_notice"] for o in ready) if policy != "single" else None,
            "c_revision_sessions": sum(o["revisions"] for o in ready) if policy != "single" else None,
            "c_code_changes": sum(o["code_changed"] for o in ready) if policy != "single" else None,
            "median_policy_elapsed_s": median(timings) if timings else None,
            "median_policy_tokens": median(tokens) if tokens else None,
        }
        if benchmark:
            measured = [row for row in group if row["total_tokens"] is not None and row["total_elapsed_s"] is not None]
            result[policy].update(
                measured_runs=len(measured),
                median_total_elapsed_s=median(row["total_elapsed_s"] for row in measured) if measured else None,
                median_total_tokens=median(row["total_tokens"] for row in measured) if measured else None,
            )
    return result


def api_tokens(stage):
    if stage["tokens"] is None:
        return None
    requests = stage.get("requests", [])
    if not requests and (stage["status"] != "completed" or stage["tokens"] != 0):
        return None
    if any(not isinstance(request.get("input"), int) or not isinstance(request.get("output"), int)
           for request in requests):
        return None
    return sum(request["input"] + request["output"] for request in requests)


def end_to_end(*stages):
    elapsed = [stage["elapsed_s"] for stage in stages]
    tokens = [api_tokens(stage) for stage in stages]
    return {
        "total_elapsed_s": round(sum(elapsed), 3) if all(value is not None for value in elapsed) else None,
        "total_tokens": sum(tokens) if all(value is not None for value in tokens) else None,
    }


async def compare_after_setup(model, case, policy, prepared):
    setup = prepared["output"] or {"status": "setup_failed", "files": {}}
    remaining_time = TIMEOUT - (prepared["elapsed_s"] or 0)
    spent = max(prepared["tokens"] or 0, api_tokens(prepared) or 0)
    if model and (remaining_time <= 0 or spent >= TOTAL_BUDGET):
        return {"status": "stopped", "reason": "Entire task budget exhausted", "tokens": None,
                "elapsed_s": 0, "output": None, "requests": []}
    return await execute(model, case, apply_policy, {"setup": setup, "policy": policy},
                         budget_total=TOTAL_BUDGET - spent, timeout_s=remaining_time)


async def run(args):
    from experiment_archive import Batch

    model = None
    if args.live:
        from model import Model

        model = Model(args.model)
    args.output.mkdir()
    checkpoint = args.checkpoint_only
    comparison = args.benchmark or checkpoint
    default_cases = CASES if args.all_cases or not comparison else BENCHMARK_CASES
    if checkpoint and not args.all_cases:
        default_cases = ("dual-dependency-uplift",)
    case_ids = list(args.case or default_cases)
    policies = BENCHMARK_POLICIES[1:] if checkpoint else BENCHMARK_POLICIES if args.benchmark else POLICIES
    archive = Batch("three_file.py",
                    [(case, policy, repeat) for repeat in range(1, args.repeats + 1)
                     for case in case_ids for policy in policies],
                    dict(dataset=DATASET, model=model.model if model else None, live=args.live,
                         budget=TOTAL_BUDGET, timeout_s=TIMEOUT, checkpoint=checkpoint,
                         benchmark=args.benchmark))
    rows = []
    setups = []
    for repeat in range(1, args.repeats + 1):
        for case_id in case_ids:
            case = CASES[case_id]
            folder = args.output / case_id / str(repeat)
            prepared = None
            offset = (repeat - 1) % len(policies)
            for policy in policies[offset:] + policies[:offset]:
                with archive.attempt(case_id, policy, repeat, secret=model.key if model else "") as archived:
                    if policy == "single":
                        action = await execute(model, case, single_agent, {"case": case_id})
                        telemetry = end_to_end(action)
                    else:
                        if prepared is None:
                            prepared = await execute(None if checkpoint else model, case, prepare,
                                                     {"case": case_id, "verify_update": comparison})
                            setup = prepared["output"] or {"status": "setup_failed", "files": {}}
                            save_sources(folder / "shared", setup["files"])
                            setups.append({"case": case_id, "repeat": repeat, "result": prepared})
                        action = await compare_after_setup(model, case, policy, prepared) if args.benchmark else await execute(
                            model, case, apply_policy, {"setup": setup, "policy": policy},
                        )
                        telemetry = end_to_end(prepared, action) if args.benchmark else {}
                    save_sources(folder / policy, (action["output"] or {}).get("files", {}))
                    row = {"case": case_id, "repeat": repeat, "policy": policy, "result": action, **telemetry}
                    rows.append(row)
                    outcome = action["output"] or {}
                    baseline = None
                    if policy != "single":
                        baseline = dict(setup["files"])
                        if "c.draft.py" in setup["files"]:
                            baseline["c.py"] = setup["files"]["c.draft.py"]
                    archived.structured_workspace(baseline, outcome.get("files", {}),
                                                  allowed={"c.py"} if policy != "single" else None)
                    archived.complete({**row, "setup": prepared if policy != "single" else None,
                                       **{key: action.get(key) for key in ("status", "reason", "tokens", "elapsed_s")}},
                                      passed=outcome.get("passed"))
            if comparison:
                journal = {"setup": setups[-1], "runs": rows[-len(policies):]}
                with (args.output / "progress.jsonl").open("a", encoding="utf-8") as log:
                    log.write(json.dumps(journal, ensure_ascii=False) + "\n")
                print(f"Finished {len(rows)}/{len(case_ids) * args.repeats * len(policies)}: {case_id}, repeat {repeat}",
                      flush=True)
    report = {
        "settings": {"dataset": DATASET, "case_families": {case_id: CASES[case_id].family for case_id in case_ids},
                     "mode": "live" if model else "replay", "opencollab": opencollab_version,
                     "model": model.model if model else None, "samples": SAMPLES, "budget": TOTAL_BUDGET,
                     "timeout_s": TIMEOUT, "repeats": args.repeats},
        "summary": summarize(rows, policies, benchmark=args.benchmark), "setups": setups, "runs": rows,
    }
    if comparison:
        report["settings"].update(
            experiment="three-file-fixed-checkpoint" if checkpoint else "three-file-design-comparison",
            python=platform.python_version(), policies=policies, temperature=0.2, thinking=False,
            budget_scope="checkpoint" if checkpoint else "whole_task",
            setup_mode="replay" if checkpoint or not model else "live", max_parallel_roles=CONCURRENCY,
            response_models=sorted({request["model"] for row in setups + rows
                                    for request in row["result"].get("requests", []) if request.get("model")}),
        )
    (args.output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--case", nargs="+", choices=CASES)
    selection.add_argument("--all-cases", action="store_true", help="Use all 60 tasks instead of the benchmark subset")
    experiment = parser.add_mutually_exclusive_group()
    experiment.add_argument("--benchmark", action="store_true", help="Compare the single-agent baseline and three notification policies")
    experiment.add_argument("--checkpoint-only", action="store_true", help="Hold A, B and the C draft fixed while testing notification policies")
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--model", help="Use a fixed model identifier for a live run")
    parser.add_argument("--repeats", type=int)
    parser.add_argument("--output", required=True, type=Path, help="Create a new output directory")
    args = parser.parse_args()
    if args.repeats is None:
        args.repeats = 3 if args.benchmark or args.checkpoint_only else 1
    if args.repeats < 1 or args.case and len(set(args.case)) != len(args.case):
        parser.error("Use a positive repeat count and distinct cases.")
    if args.output.exists() or not args.output.parent.is_dir():
        parser.error("--output must name a new directory under an existing parent.")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
