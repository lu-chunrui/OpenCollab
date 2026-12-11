"""Deterministic cases for the three-file checkpoint experiment."""

from dataclasses import dataclass
from textwrap import indent


DATASET = "three-file-checkpoint-v2"
SAMPLES = (-20, -3, -2, -1, 0, 1, 5, 12, 100)
OLD_A = "def read_value(value):\n    return value + 5\n\n\ndef bump(value):\n    return value\n"
A_V2 = "def read_value(value):\n    return value + 10\n\n\ndef bump(value):\n    return value + 1\n"


def consumer(role: str, helper: str, expression: str) -> str:
    return f"from a import {helper}\n\n\ndef produce_{role}(value):\n    return {expression}\n"


C_DRAFT = consumer("c", "read_value", "read_value(value)")
DUAL_DRAFT = consumer("c", "read_value, bump", "read_value(value) + bump(value) - (value + 1)")
DUAL_DRAFT_TASK = "初稿同时调用 read_value(value) 和 bump(value)，从它们的和中扣除 value + 1。"


@dataclass(frozen=True)
class Case:
    family: str
    task: str
    expected_increment: int
    v3: str
    b: str
    c: str = C_DRAFT
    breaks_draft: bool = False
    c_draft: str = C_DRAFT
    c_draft_task: str = "在 v2 中直接用 read_value(value) 的结果。"
    rename_pairs: tuple[tuple[str, str], ...] = ()


def upstream(body: str, *, signature="value", name="read_value", bump=1) -> str:
    return f"def {name}({signature}):\n{indent(body, '    ')}\n\n\ndef bump(value):\n    return value + {bump}\n"


def use_bump(family: str, task: str, increment: int, v3: str, **options) -> Case:
    return Case(family, task + " b.py 的 produce_b 必须调用 bump 并返回该结果。",
                increment, v3, consumer("b", "bump", "bump(value)"), **options)


def rename(increment: int) -> Case:
    return Case(
        "rename",
        f"把 a.py 的 read_value 重命名为 read_current，返回 value + {increment}，移除旧名字并保留 bump。"
        "b.py 的 produce_b 必须调用新名字并返回结果。",
        increment, upstream(f"return value + {increment}", name="read_current"),
        consumer("b", "read_current", "read_current(value)"),
        consumer("c", "read_current", f"read_current(value) + ({10 - increment})"),
        breaks_draft=True,
        rename_pairs=(("read_value", "read_current"),),
    )


def required_keyword(name: str, amount: int) -> Case:
    return Case(
        "required-keyword",
        f"让 a.py 的 read_value(value, *, {name}) 必须显式接收 {name}，并返回 value + {name}，保留 bump。"
        f"b.py 的 produce_b 必须传 {name}={amount} 并返回该结果。",
        amount, upstream(f"return value + {name}", signature=f"value, *, {name}"),
        consumer("b", "read_value", f"read_value(value, {name}={amount})"),
        consumer("c", "read_value", f"read_value(value, {name}=10)"),
        breaks_draft=True,
    )


def record_result(base: int, reserved: int, b_key: str, c_key: str) -> Case:
    values = {"base": base, "reserved": reserved}
    return Case(
        "return-shape",
        f"让 a.py 的 read_value 返回包含 base 和 reserved 的字典，两个值分别是 value + {base} 和 value + {reserved}，"
        f"保留 bump。b.py 的 produce_b 必须调用它并返回 {b_key}。",
        values[b_key], upstream(f'return {{"base": value + {base}, "reserved": value + {reserved}}}'),
        consumer("b", "read_value", f'read_value(value)["{b_key}"]'),
        consumer("c", "read_value", f'read_value(value)["{c_key}"] + ({10 - values[c_key]})'),
        breaks_draft=True,
    )


CASES = {
    "b-only": use_bump("b-only", "在 a.py 里把 bump(value) 改为返回 value + 2，保留 read_value。", 2,
                       upstream("return value + 10", bump=2)),
    "rename": rename(10),
    "required-keyword": required_keyword("bias", 20),
    "return-shape": record_result(10, 30, "reserved", "base"),
    "equivalent": use_bump("equivalent", "把 bump 改为返回 value + 3，把 read_value 重写成先赋给局部变量再返回，保持行为。",
                           3, upstream("result = value + 10\nreturn result", bump=3)),
    "no-update": use_bump("no-update", "直接用 a.py 已有的 bump，无需改动 a.py。", 1, ""),
}

for name, increment, expression in (
    ("b-only-decrement", -2, "value - 2"),
    ("b-only-identity", 0, "value"),
    ("b-only-split-add", 7, "(value + 3) + 4"),
    ("b-only-subtract-negative", 9, "value - (-9)"),
):
    v3 = A_V2.replace("return value + 1\n", f"return {expression}\n")
    CASES[name] = use_bump("b-only", f"把 bump 改成返回 {expression}，保持 read_value。", increment, v3)

for name, increment in (("identity", 0), ("discount", -4), ("uplift", 18), ("premium", 50)):
    CASES[f"rename-{name}"] = rename(increment)

for name, parameter, amount in (
    ("offset", "offset", -3), ("adjustment", "adjustment", 0),
    ("delta", "delta", 4), ("surcharge", "surcharge", 32),
):
    CASES[f"required-keyword-{name}"] = required_keyword(parameter, amount)

for name, base, reserved, b_key, c_key in (
    ("swapped", 24, 10, "base", "reserved"), ("renormalize", 5, 19, "reserved", "base"),
    ("negative-base", -7, 10, "base", "reserved"), ("both-shifted", -3, 0, "reserved", "base"),
):
    CASES[f"return-shape-{name}"] = record_result(base, reserved, b_key, c_key)

for number, (name, expression) in enumerate((
    ("commute", "10 + value"), ("cancel", "value + 16 - 6"),
    ("subtract-negative", "value - (-10)"), ("split-add", "(value + 3) + 7"),
), start=4):
    CASES[f"equivalent-{name}"] = use_bump(
        "equivalent", f"把 bump 改为返回 value + {number}，并把 read_value 改成返回 {expression}。",
        number, upstream(f"return {expression}", bump=number),
    )

for name, expression, increment in (
    ("use-read", "read_value(value)", 10), ("discount", "bump(value) - 4", -3),
    ("combine", "read_value(value) + bump(0)", 11), ("normalize", "read_value(bump(value)) - 1", 10),
):
    helper = {"use-read": "read_value", "discount": "bump"}.get(name, "read_value, bump")
    CASES[f"no-update-{name}"] = Case(
        "no-update", f"保持 a.py 不变，在 b.py 的 produce_b 中返回 {expression}。",
        increment, "", consumer("b", helper, expression),
    )

for name, default, explicit, body_offset in (
    ("preserved", 10, 17, 0), ("offset-compensated", 2, 9, 8), ("decreased", 0, 21, 0),
    ("increased", 16, 3, 0), ("negative", -5, -2, 0),
):
    body = f"value + bias + {body_offset}"
    CASES[f"optional-default-{name}"] = Case(
        "optional-default",
        f"把 a.py 的 read_value 改成 read_value(value, *, bias={default}) 并返回 {body}，保留 bump。"
        f"b.py 的 produce_b 必须传 bias={explicit} 并返回结果。",
        explicit + body_offset, upstream(f"return {body}", signature=f"value, *, bias={default}"),
        consumer("b", "read_value", f"read_value(value, bias={explicit})"),
        consumer("c", "read_value", f"read_value(value, bias={10 - body_offset})")
        if default + body_offset != 10 else C_DRAFT,
        breaks_draft=default + body_offset != 10,
    )

for name, signature, body, b_args, c_args, amount, draft_args, unchanged in (
    ("compatible", "value, /", "value + 10", "value", "value", 10, "value", True),
    ("keyword-caller", "value, /", "value + 10", "value", "value", 10, "value=value", False),
    ("required-offset", "value, offset, /", "value + offset", "value, 8", "value, 10", 8, "value", False),
    ("changed-default", "value, offset=3, /", "value + offset", "value, 20", "value, 10", 20, "value", False),
    ("reordered", "offset, value, /", "value + offset", "4, value", "10, value", 4, "value", False),
):
    CASES[f"positional-only-{name}"] = Case(
        "positional-only",
        f"把 a.py 的函数改成 read_value({signature}) 并返回 {body}，保留 bump。"
        f"b.py 的 produce_b 必须返回 read_value({b_args})。",
        amount, upstream(f"return {body}", signature=signature),
        consumer("b", "read_value", f"read_value({b_args})"),
        consumer("c", "read_value", f"read_value({c_args})"), breaks_draft=not unchanged,
        c_draft=consumer("c", "read_value", f"read_value({draft_args})"),
        c_draft_task=f"初稿必须直接返回 read_value({draft_args})。",
    )

for bump, (name, condition, extra) in enumerate((
    ("negative", "value < 0", 3), ("zero", "value == 0", -2), ("upper-limit", "value >= 12", 8),
    ("minus-two", "value == -2", 5), ("outliers", "value < -2 or value > 15", -6),
), start=11):
    CASES[f"edge-behavior-{name}"] = use_bump(
        "edge-behavior",
        f"让 bump 返回 value + {bump}，并让 read_value 在 {condition} 时返回 value + {10 + extra}，其余输入仍返回 value + 10。",
        bump, upstream(f"return value + {10 + extra} if {condition} else value + 10", bump=bump),
        c=consumer("c", "read_value", f"read_value(value) - ({extra} if {condition} else 0)"),
        breaks_draft=True,
    )

for bump, (name, condition, equivalent) in enumerate((
    ("negative", "value < 0", "10 + value"), ("zero", "value == 0", "value + 20 - 10"),
    ("inclusive", "value >= 12", "value - (-10)"), ("minus-three", "value == -3", "value + (4 + 6)"),
    ("outliers", "value < -2 or value > 15", "value - 4 + 14"),
), start=21):
    CASES[f"branch-equivalent-{name}"] = use_bump(
        "branch-equivalent",
        f"让 bump 返回 value + {bump}，把 read_value 改为在 {condition} 时返回 {equivalent}，其余输入返回 value + 10。",
        bump, upstream(f"return {equivalent} if {condition} else value + 10", bump=bump),
    )

for name, bump, read in (("uplift", 4, 10), ("discount", -3, 10), ("identity", 0, 10),
                         ("large-offset", 18, 10), ("both-changed", 5, 12)):
    CASES[f"dual-dependency-{name}"] = use_bump(
        "dual-dependency", f"让 a.py 的 bump 返回 value + {bump}，read_value 返回 value + {read}。",
        bump, upstream(f"return value + {read}", bump=bump),
        c=consumer("c", "read_value, bump", f"read_value(value) + bump(value) - (value + {bump + read - 10})"),
        breaks_draft=True, c_draft=DUAL_DRAFT, c_draft_task=DUAL_DRAFT_TASK,
    )

for name, task, v3 in (
    ("comment", "在 a.py 顶部加一个注释", "# Helpers\n" + A_V2),
    ("spacing", "给 read_value 的参数列表加空格", A_V2.replace("read_value(value)", "read_value( value )")),
    ("parentheses", "给 read_value 的返回表达式加括号", A_V2.replace("return value + 10", "return (value + 10)")),
    ("line-wrap", "用括号把 read_value 的加法表达式拆成两行", A_V2.replace("return value + 10", "return (value\n            + 10)")),
    ("trailing-comma", "给 read_value 的参数列表加尾随逗号", A_V2.replace("read_value(value)", "read_value(value,)")),
):
    CASES[f"format-only-{name}"] = use_bump("format-only", f"{task}，保持两个函数行为不变。", 1, v3)


# These inputs are used by the fixed-checkpoint runner after the workflow returns.
CHECKPOINT_HOLDOUT_SAMPLES = (-113, -38, -20, -10, -3, 2, 8, 19, 21, 29, 41, 49, 103)
CHECKPOINT_HOLDOUT_CASES = {
    "checkpoint-holdout-keyword": required_keyword("reserve", -9),
    "checkpoint-holdout-record": record_result(31, -12, "reserved", "base"),
    "checkpoint-holdout-two-helpers": use_bump(
        "dual-dependency", "让 bump 返回 value + 6，并让 read_value 返回 value + 16。",
        6, upstream("return value + 16", bump=6),
        c=consumer("c", "read_value, bump", "read_value(value) + bump(value) - (value + 12)"),
        breaks_draft=True, c_draft=DUAL_DRAFT, c_draft_task=DUAL_DRAFT_TASK,
    ),
    "checkpoint-holdout-equivalent": use_bump(
        "equivalent", "把 read_value 的加法重排成 value - 7 + 17，并让 bump 返回 value + 8。",
        8, upstream("return value - 7 + 17", bump=8),
    ),
    "checkpoint-holdout-unrelated": use_bump(
        "b-only", "保持 read_value 的行为，将 bump 改成返回 value + 33。",
        33, upstream("return value + 10", bump=33),
    ),
}

for name, condition, offset, increment in (
    ("window", "17 <= value < 23", 7, 25),
    ("negative-tail", "value < -7", -6, 26),
    ("outliers", "value <= -16 or value > 46", 8, 27),
):
    CHECKPOINT_HOLDOUT_CASES[f"checkpoint-holdout-{name}"] = use_bump(
        "edge-behavior",
        f"让 bump 返回 value + {increment}，read_value 在 {condition} 时返回 value + {10 + offset}，其余返回 value + 10。",
        increment, upstream(f"return value + {10 + offset} if {condition} else value + 10", bump=increment),
        c=consumer("c", "read_value", f"read_value(value) - ({offset} if {condition} else 0)"),
        breaks_draft=True,
    )

CASES.update(CHECKPOINT_HOLDOUT_CASES)
