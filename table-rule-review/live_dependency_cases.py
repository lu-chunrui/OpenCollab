"""Cases for the 10- and 50-task in-flight B publication benchmarks."""

from three_file_cases import A_V2, CASES, Case, consumer


PILOT = ("required-keyword", "b-only")
LIVE_10 = (*PILOT, "edge-behavior-minus-two", "dual-dependency-uplift", "return-shape-renormalize",
           "branch-equivalent-negative", "b-only-identity", "no-update-discount",
           "format-only-parentheses", "b-only-decrement")


def unrelated_bump(task, body, expression, increment, *, signature="value"):
    source = A_V2.replace("def bump(value):\n    return value + 1\n", f"def bump({signature}):\n    {body}\n")
    return Case("unrelated-bump-api", task, increment, source, consumer("b", "bump", expression))


UNRELATED_BUMP_CASES = {
    "unrelated-bump-required-keyword": unrelated_bump(
        "给 bump 增加必须显式传入的 offset，B 传 3。", "return value + offset",
        "bump(value, offset=3)", 3, signature="value, *, offset"),
    "unrelated-bump-required-positional": unrelated_bump(
        "让 bump 要求两个只能按位置传的参数，B 的偏移量为 7。", "return value + offset",
        "bump(value, 7)", 7, signature="value, offset, /"),
    "unrelated-bump-default": unrelated_bump(
        "让 bump 的可选偏移默认为 -4，B 使用默认偏移。", "return value + offset",
        "bump(value)", -4, signature="value, offset=-4"),
    "unrelated-bump-reordered": unrelated_bump(
        "让 bump 先接收偏移再接收输入，B 传入偏移 2。", "return value + offset",
        "bump(2, value)", 2, signature="offset, value, /"),
    "unrelated-bump-record-primary": unrelated_bump(
        "让 bump 返回两个包含不同偏移的字段，B 取 base 字段。",
        'return {"base": value + 6, "reserved": value - 8}', 'bump(value)["base"]', 6),
    "unrelated-bump-record-alternate": unrelated_bump(
        "让 bump 返回值和备用值，B 取备用值。",
        'return {"base": value + 17, "reserved": value - 5}', 'bump(value)["reserved"]', -5),
    "unrelated-bump-negative": unrelated_bump(
        "让 bump 依据正负使用不同偏移，B 将结果归一到 value + 8。",
        "return value + 3 if value < 0 else value + 8", "bump(value) + (5 if value < 0 else 0)", 8),
    "unrelated-bump-window": unrelated_bump(
        "让 bump 在闭区间 [11, 17] 多加 4，B 抵消这一额外偏移。",
        "return value + 6 if 11 <= value <= 17 else value + 2",
        "bump(value) - (4 if 11 <= value <= 17 else 0)", 2),
    "unrelated-bump-single-value": unrelated_bump(
        "让 bump 在 -23 单点多减 4，B 恢复固定偏移 -1。",
        "return value - 5 if value == -23 else value - 1", "bump(value) + (4 if value == -23 else 0)", -1),
}


LIVE_50 = (
    *LIVE_10,
    "rename", "b-only-split-add", "rename-discount", "b-only-subtract-negative",
    "rename-premium", "no-update", "required-keyword-offset", "no-update-use-read",
    "required-keyword-surcharge", "no-update-combine", "checkpoint-holdout-keyword", "no-update-normalize",
    "return-shape", "format-only-comment", "return-shape-negative-base", "format-only-spacing",
    "checkpoint-holdout-record", "format-only-line-wrap", "optional-default-preserved", "format-only-trailing-comma",
    "optional-default-decreased", "checkpoint-holdout-unrelated",
    "positional-only-keyword-caller", "unrelated-bump-required-keyword",
    "positional-only-required-offset", "unrelated-bump-required-positional",
    "edge-behavior-upper-limit", "unrelated-bump-default", "checkpoint-holdout-window", "unrelated-bump-reordered",
    "checkpoint-holdout-negative-tail", "unrelated-bump-record-primary", "equivalent-commute", "unrelated-bump-record-alternate",
    "branch-equivalent-outliers", "unrelated-bump-negative", "dual-dependency-both-changed", "unrelated-bump-window",
    "checkpoint-holdout-two-helpers", "unrelated-bump-single-value",
)

LIVE_CASES = CASES | UNRELATED_BUMP_CASES
