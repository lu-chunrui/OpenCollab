"""OpenCollab experiment for a second upstream edit while C is drafting."""

import argparse
import ast
import asyncio
import json
from pathlib import Path
from statistics import median
from time import perf_counter
from types import ModuleType, SimpleNamespace

from opencollab import __version__ as opencollab_version
from opencollab.application.workflow import WorkflowContext
from opencollab.application.workflow_registry import workflow

from three_file_cases import A_V2, CASES, DATASET, OLD_A, SAMPLES, Case
from workflow import CONCURRENCY, TIMEOUT, TOTAL_BUDGET, notification, patch, record


POLICIES = ("late", "always", "impact")
HELPERS = {"read_value", "read_current", "bump"}
RULES = (
    "只提交 Python 源码，不要用 Markdown 代码块。只用简短的函数、赋值、条件、返回、"
    "简单整数加减和字典下标。不要添加注解、文档字符串、循环或其他导入。"
)
CODE_FIELD = {"type": "string", "minLength": 1, "maxLength": 2400}
CODE = record(code=CODE_FIELD)
B_CODE = record(code=CODE_FIELD, a_patch={"type": "string", "maxLength": 2400})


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


def check(upstream: str, source: str, role: str, increment: int) -> dict:
    expected = [value + increment for value in SAMPLES]
    try:
        a = load_source(upstream, "a")
        if role == "a":
            actual = [a.read_value(value) for value in SAMPLES]
            bump_ok = [a.bump(value) for value in SAMPLES] == [value + 1 for value in SAMPLES]
        else:
            produce = getattr(load_source(source, role, a), f"produce_{role}")
            actual = [produce(value) for value in SAMPLES]
            bump_ok = True
        passed = bump_ok and all(type(value) is int and value == wanted for value, wanted in zip(actual, expected))
        observed = [value if type(value) is int else f"<返回类型 {type(value).__name__}>" for value in actual]
        return {"passed": passed, "actual": observed, "expected": expected}
    except (SyntaxError, AttributeError, ImportError, NameError, TypeError, ValueError, KeyError) as error:
        return {"passed": False, "error": str(error)}


@workflow(name="three-file-checkpoint-prepare")
async def prepare(ctx, inputs):
    case = CASES[inputs["case"]]
    await ctx.phase("a-v2")
    answer = await ctx.agent(
        f"{RULES}\n你负责 a.py。把 read_value(value) 更新为返回 value + 10，"
        f"把 bump(value) 更新为返回 value + 1。用 structured_output 提交完整源码。\n旧版本：\n{OLD_A}",
        schema=CODE, label="a", thinking=False, budget=5000,
    )
    a_v2 = (answer or {}).get("code", "")
    a_check = check(a_v2, "", "a", 10)
    files = {"a.v1.py": OLD_A, "a.v2.py": a_v2}
    events = [{"event": "a_v2_written", "role": "a", "revision": 2}]
    if not a_check["passed"]:
        return {"status": "setup_failed", "a_check": a_check, "files": files, "events": events}

    await ctx.phase("b-and-c")
    c_task = "你负责 c.py。produce_c(value) 必须调用 a.py 中的共享助手，并返回整数 value + 10。"

    async def make_b():
        result = await ctx.agent(
            f"{RULES}\n你负责 b.py。{case.task}\n"
            "用 structured_output 提交 code（完整 b.py）和 a_patch（更新后的完整 a.py，无需更新时填空字符串）。"
            f"\n你读到的是 a.py v2：\n{a_v2}",
            schema=B_CODE, label="b", thinking=False, budget=6000,
        )
        events.append({"event": "b_finished", "role": "b", "read_revision": 2})
        if result and result.get("a_patch") and result["a_patch"] != a_v2:
            events.append({"event": "a_v3_proposed", "role": "b", "revision": 3})
        return result

    async def make_c():
        result = await ctx.agent(
            f"{RULES}\n{c_task} {case.c_draft_task} "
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
    return {
        "status": "ready", "files": files, "revision": revision, "events": events,
        "a_check": a_check, "b_check": check(a_latest, b_source, "b", case.expected_increment),
        "c_on_v2": check(a_v2, c_draft, "c", 10), "c_on_latest": check(a_latest, c_draft, "c", 10),
    }


@workflow(name="three-file-checkpoint-compare")
async def apply_policy(ctx, inputs):
    setup, policy = inputs["setup"], inputs["policy"]
    await ctx.phase("c-checkpoint")
    if setup["status"] != "ready":
        return {"passed": False, "status": "setup_failed", "files": setup["files"], "notified": False, "revisions": 0}

    files = dict(setup["files"])
    initial, latest, draft = files["a.v2.py"], files["a.py"], files["c.draft.py"]
    if policy == "impact":
        diff, reason = notification(initial, latest, "symbol", "read_value")
    elif policy == "always" and initial != latest:
        diff, reason = patch(initial, latest), "file_changed"
    else:
        diff, reason = None, "unchanged" if initial == latest else "commit_without_notice"
    final = draft
    if diff:
        result = await ctx.agent(
            f"{RULES}\n你负责 c.py。produce_c(value) 必须调用 a.py 的共享助手并返回整数 value + 10。"
            f"根据差异审查草稿，必要时更新。用 structured_output 提交完整 c.py。\n草稿：\n{draft}\n"
            f"上游变更：\n{diff}",
            schema=CODE, label="c_revise", thinking=False, budget=7000,
        )
        final = (result or {}).get("code", "")
    files["c.py"] = final
    final_check = check(latest, final, "c", 10)
    valid_draft = setup["c_on_v2"]["passed"]
    draft_survives = setup["c_on_latest"]["passed"]
    return {
        "status": "complete", "files": files, "notified": bool(diff), "reason": reason, "diff": diff,
        "revisions": int(bool(diff)), "code_changed": final != draft, "c_check": final_check,
        "passed": final_check["passed"] and setup["b_check"]["passed"],
        "unnecessary_notice": bool(diff) and valid_draft and draft_survives,
        "missed_notice": not diff and valid_draft and not draft_survives,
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
            "c": {"code": self.case.c_draft}, "c_revise": {"code": self.case.c},
        }[self.label]
        return await self.capture.execute_with_runtime(payload, None)


async def execute(model, case, flow, inputs):
    if model is None:
        factory = SimpleNamespace(build_workflow_session=lambda **options: ReplaySession(case, options))
        ctx = WorkflowContext(factory, budget_total=TOTAL_BUDGET, max_concurrency=CONCURRENCY, limit_mode="explicit")
        output = await asyncio.wait_for(flow(ctx, inputs), TIMEOUT)
        return {"status": "completed", "output": output, "tokens": None, "elapsed_s": None}
    start = perf_counter()
    result = await model.run(flow, inputs)
    return {**result, "elapsed_s": round(perf_counter() - start, 3)}


def save_sources(path: Path, files: dict):
    path.mkdir(parents=True, exist_ok=False)
    for name, contents in files.items():
        (path / name).write_text(contents, encoding="utf-8")


def summarize(rows: list[dict]) -> dict:
    result = {}
    for policy in POLICIES:
        group = [row for row in rows if row["policy"] == policy]
        outcomes = [row["result"]["output"] or {} for row in group]
        ready = [outcome for outcome in outcomes if outcome.get("status") == "complete"]
        timings = [row["result"]["elapsed_s"] for row in group if row["result"]["elapsed_s"] is not None]
        tokens = [row["result"]["tokens"] for row in group if row["result"]["tokens"] is not None]
        result[policy] = {
            "runs": len(group), "complete": len(ready), "passed": sum(o.get("passed", False) for o in ready),
            "notices": sum(o["notified"] for o in ready), "unnecessary_notices": sum(o["unnecessary_notice"] for o in ready),
            "missed_notices": sum(o["missed_notice"] for o in ready),
            "c_revision_sessions": sum(o["revisions"] for o in ready),
            "c_code_changes": sum(o["code_changed"] for o in ready),
            "median_policy_elapsed_s": median(timings) if timings else None,
            "median_policy_tokens": median(tokens) if tokens else None,
        }
    return result


async def run(args):
    model = None
    if args.live:
        from model import Model

        model = Model()
    args.output.mkdir()
    case_ids = list(args.case or CASES)
    rows = []
    setups = []
    for repeat in range(1, args.repeats + 1):
        for case_id in case_ids:
            case = CASES[case_id]
            folder = args.output / case_id / str(repeat)
            prepared = await execute(model, case, prepare, {"case": case_id})
            setup = prepared["output"] or {"status": "setup_failed", "files": {}}
            save_sources(folder / "shared", setup["files"])
            setups.append({"case": case_id, "repeat": repeat, "result": prepared})
            offset = (repeat - 1) % len(POLICIES)
            for policy in POLICIES[offset:] + POLICIES[:offset]:
                action = await execute(model, case, apply_policy, {"setup": setup, "policy": policy})
                save_sources(folder / policy, (action["output"] or {}).get("files", {}))
                rows.append({"case": case_id, "repeat": repeat, "policy": policy, "result": action})
    report = {
        "settings": {"dataset": DATASET, "case_families": {case_id: CASES[case_id].family for case_id in case_ids},
                     "mode": "live" if model else "replay", "opencollab": opencollab_version,
                     "model": model.model if model else None, "samples": SAMPLES, "budget": TOTAL_BUDGET,
                     "timeout_s": TIMEOUT, "repeats": args.repeats},
        "summary": summarize(rows), "setups": setups, "runs": rows,
    }
    (args.output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(report["summary"], ensure_ascii=False, indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", nargs="+", choices=CASES)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--output", required=True, type=Path, help="Create a new output directory")
    args = parser.parse_args()
    if args.repeats < 1 or args.case and len(set(args.case)) != len(args.case):
        parser.error("Use a positive repeat count and distinct cases.")
    if args.output.exists() or not args.output.parent.is_dir():
        parser.error("--output must name a new directory under an existing parent.")
    asyncio.run(run(args))


if __name__ == "__main__":
    main()
