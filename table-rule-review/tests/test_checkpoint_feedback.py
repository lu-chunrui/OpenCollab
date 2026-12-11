import asyncio
from dataclasses import replace
from unittest.mock import patch

from three_file import (A_V2, CASES, CONTEXT_DRAFT_POLICY, CONTEXT_EXPLICIT_PROMPT_POLICY, PRECHECK_GATED_DRAFT_POLICY,
                        VERIFIED_DRAFT_POLICY, apply_policy, check, draft_probe_inputs)


def run_checkpoint(case_name, policy, candidates):
    class ScriptedContext:
        def __init__(self):
            self.calls = []
            self.candidates = iter(candidates)

        async def phase(self, name):
            pass

        async def agent(self, prompt, *, label, **options):
            self.calls.append((label, prompt))
            response = next(self.candidates)
            return response if isinstance(response, dict) else {"code": response}

    case = CASES[case_name]
    latest = case.v3 or A_V2
    ctx = ScriptedContext()
    setup = {
        "status": "ready",
        "files": {"a.v2.py": A_V2, "a.py": latest, "b.py": case.b, "c.draft.py": case.c_draft},
        "c_on_v2": check(A_V2, case.c_draft, "c", 10),
        "c_on_latest": check(latest, case.c_draft, "c", 10),
        "b_check": {"passed": True},
    }
    result = asyncio.run(apply_policy(ctx, {"setup": setup, "policy": policy}))
    return ctx.calls, result


def test_boundary_feedback_retries_once_and_baseline_keeps_original_prompt():
    name = "edge-behavior-minus-two"
    case = CASES[name]
    assert {-3, -2, -1} <= set(draft_probe_inputs(A_V2, case.v3))
    failed_example = {"input": -2, "expected": 8, "actual": 13}

    baseline_calls, baseline = run_checkpoint(name, "draft-impact", [case.c_draft])
    assert [label for label, _ in baseline_calls] == ["c_revise"]
    assert not baseline["passed"]
    assert "公开检查" not in baseline_calls[0][1]

    calls, result = run_checkpoint(name, VERIFIED_DRAFT_POLICY, [case.c_draft, case.c])
    assert [label for label, _ in calls] == ["c_revise", "c_retry"]
    assert '"input": -2, "expected": 8, "actual": 13' in calls[1][1]
    assert result["public_checks"]["first_failures"] == [failed_example]
    assert result["public_checks"]["final_failures"] == []
    assert result["passed"]


def test_failed_retry_stops_and_passing_first_revision_leaves_no_retry():
    name = "edge-behavior-minus-two"
    case = CASES[name]
    calls, result = run_checkpoint(name, VERIFIED_DRAFT_POLICY, [case.c_draft, case.c_draft])
    assert len(calls) == 2
    assert result["status"] == "verification_failed"
    assert not result["passed"]

    calls, result = run_checkpoint(name, VERIFIED_DRAFT_POLICY, [case.c])
    assert [label for label, _ in calls] == ["c_revise"]
    assert result["passed"]


def test_unrelated_change_does_not_start_a_model_call():
    for policy in (VERIFIED_DRAFT_POLICY, CONTEXT_DRAFT_POLICY, PRECHECK_GATED_DRAFT_POLICY):
        calls, result = run_checkpoint("b-only", policy, [])
        assert calls == []
        assert not result["notified"]
        assert result["passed"]


def test_changed_notice_stays_identical_while_repair_sees_unchanged_helper():
    name = "dual-dependency-identity"
    case = CASES[name]
    baseline_calls, baseline = run_checkpoint(name, VERIFIED_DRAFT_POLICY, [case.c_draft, case.c])
    calls, result = run_checkpoint(name, CONTEXT_DRAFT_POLICY, [case.c_draft, case.c])
    assert result["diff"] == baseline["diff"]
    assert result["notified"] == baseline["notified"]
    assert result["reason"] == baseline["reason"]
    assert "def read_value" not in result["diff"]
    assert result["repair_context"] == {"first_helpers": ["read_value"], "retry_extra_helpers": []}
    assert all("def read_value(value):\n    return value + 10" in prompt for _, prompt in calls)
    assert all("def read_value(value):" not in prompt for _, prompt in baseline_calls)
    assert [label for label, _ in calls] == ["c_revise", "c_retry"]
    assert result["passed"]


def test_retry_receives_unchanged_helper_newly_called_by_first_candidate():
    name = "required-keyword"
    case = CASES[name]
    draft_revision = "from a import bump\n\ndef produce_c(value):\n    return bump(value)\n"
    calls, result = run_checkpoint(name, CONTEXT_DRAFT_POLICY, [draft_revision, case.c])
    assert result["repair_context"] == {"first_helpers": [], "retry_extra_helpers": ["bump"]}
    assert "def bump(value):" not in calls[0][1]
    assert "def bump(value):\n    return value + 1" in calls[1][1]


def test_context_prompt_requires_using_the_helper_result_in_both_attempts():
    name = "edge-behavior-upper-limit"
    case = CASES[name]
    discarded_result = "from a import read_value\n\ndef produce_c(value):\n    read_value(value)\n    return value + 10\n"
    baseline_calls, baseline = run_checkpoint(name, CONTEXT_DRAFT_POLICY, [discarded_result, case.c])
    calls, result = run_checkpoint(name, CONTEXT_EXPLICIT_PROMPT_POLICY, [discarded_result, case.c])

    guidance = "共享助手的返回值必须参与 produce_c 的返回值计算"
    assert all(guidance not in prompt for _, prompt in baseline_calls)
    assert [label for label, _ in calls] == ["c_revise", "c_retry"]
    assert all(guidance in prompt for _, prompt in calls)
    assert result["public_checks"]["first_failures"][0]["error"] == "源码超出实验支持的 Python 子集"
    assert baseline["public_checks"] == result["public_checks"]
    assert result["passed"]


def test_context_probe_detects_call_that_cannot_affect_output():
    name = "edge-behavior-upper-limit"
    case = CASES[name]
    identical_branches = ("from a import read_value\n\ndef produce_c(value):\n"
                          "    base = read_value(value)\n"
                          "    return value + 10 if base == value + 10 else value + 10\n")
    assert check(case.v3, identical_branches, "c", 10)["passed"]
    calls, result = run_checkpoint(name, CONTEXT_DRAFT_POLICY, [identical_branches, case.c])
    assert [label for label, _ in calls] == ["c_revise", "c_retry"]
    assert "改变共享助手的返回值后" in calls[1][1]
    assert result["public_checks"]["final_failures"] == []
    assert result["passed"]


def test_context_probe_catches_the_branch_that_bypasses_the_helper():
    name = "edge-behavior-upper-limit"
    case = CASES[name]
    bypass = ("from a import read_value\n\ndef produce_c(value):\n"
              "    base = read_value(value)\n    return base if value < 12 else value + 10\n")
    calls, result = run_checkpoint(name, CONTEXT_DRAFT_POLICY, [bypass, case.c])
    assert [label for label, _ in calls] == ["c_revise", "c_retry"]
    assert result["public_checks"]["first_failures"][0]["inputs"] == [12, 13]
    assert result["public_checks"]["final_failures"] == []
    assert result["passed"]


def test_gated_draft_reviews_passed_checks_when_a_dependency_changes():
    for name in ("optional-default-offset-compensated", "branch-equivalent-minus-three"):
        calls, result = run_checkpoint(name, PRECHECK_GATED_DRAFT_POLICY,
                                       [{"verdict": "skip", "reason": "等价的上游改写"}])
        assert [label for label, _ in calls] == ["impact_review"]
        assert "相关上游差异" in calls[0][1]
        assert result["files"]["c.py"] == CASES[name].c_draft
        assert result["diff"] and result["public_checks"]["draft_failures"] == []
        assert result["reason"] == "reviewer_confirmed_compatible_draft"
        assert result["impact_review"]["verdict"] == "skip"
        assert not result["notified"] and not result["unnecessary_notice"]
        assert result["passed"]


def test_gated_draft_revises_when_reviewer_finds_an_input_not_covered_by_public_probes():
    sample = CASES["edge-behavior-upper-limit"]
    case = replace(sample, v3=sample.v3.replace("value >= 12", "value - 1 == 11"),
                   c=sample.c.replace("value >= 12", "value - 1 == 11"))
    reason = "输入 12 时进入未覆盖的分支，助手返回 30 而任务要求 22"
    with patch.dict(CASES, {"review-edge": case}):
        calls, result = run_checkpoint("review-edge", PRECHECK_GATED_DRAFT_POLICY,
                                       [{"verdict": "notify", "reason": reason}, case.c])
    assert [label for label, _ in calls] == ["impact_review", "c_revise"]
    assert "value - 1 == 11" in calls[0][1]
    assert reason in calls[1][1]
    assert result["public_checks"]["draft_failures"] == []
    assert result["notified"] and result["passed"]


def test_gated_draft_sends_a_failing_probe_to_the_explicit_revision_prompt():
    name = "edge-behavior-upper-limit"
    calls, result = run_checkpoint(name, PRECHECK_GATED_DRAFT_POLICY, [CASES[name].c])
    assert [label for label, _ in calls] == ["c_revise"]
    assert '"input": 12, "expected": 22, "actual": 30' in calls[0][1]
    assert "每条返回路径" in calls[0][1]
    assert result["notified"] and not result["public_checks"]["final_failures"]
    assert result["passed"]
