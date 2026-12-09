import json
import unittest
from collections import Counter
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

from cases import CASES, CASES_BY_ID, CallPlan
from run import replay, summarize
from workflow import STRATEGIES, BeforeWrite, acceptance, dependency_workflow, notification


class NotificationTest(unittest.IsolatedAsyncioTestCase):
    def test_hand_labelled_plans_against_latest_code(self):
        self.assertEqual(len(CASES), 200)
        self.assertEqual(len(CASES_BY_ID), len(CASES))
        self.assertEqual(len({(case.helper.target, case.before, case.after) for case in CASES}), len(CASES))
        self.assertEqual(len({case.source_id for case in CASES if case.source_id}), 18)
        calls_per_helper = Counter(case.helper.target for case in CASES)
        self.assertEqual(len(calls_per_helper), 20)
        self.assertEqual(set(calls_per_helper.values()), {10})
        affected_per_helper = Counter(case.helper.target for case in CASES if case.requires_revision)
        self.assertEqual(affected_per_helper, dict.fromkeys(calls_per_helper, 5))
        for case in CASES:
            with self.subTest(case=case.id):
                v1 = replace(case, after=case.before)
                baseline = case.helper.baseline.payload()
                self.assertTrue(acceptance(v1, baseline)["passed"])
                self.assertTrue(acceptance(case, case.expected.payload())["passed"])
                self.assertEqual(acceptance(case, baseline)["passed"], not case.requires_revision)

    def test_filters_comments_and_unrelated_functions(self):
        for key in ("normalize_newlines__comment", "slugify__unrelated-function"):
            case = CASES_BY_ID[key]
            self.assertIsNotNone(notification(case.before, case.after, "file", case.helper.target)[0])
            self.assertIsNone(notification(case.before, case.after, "symbol", case.helper.target)[0])

    def test_helper_only_change_is_not_missed(self):
        before = "def deliver(value):\n    return convert(value)\n\ndef convert(value):\n    return value\n"
        after = before.replace("return value", "return value * 2")
        diff, reason = notification(before, after, "symbol", "deliver")
        self.assertEqual(reason, "tracked_function_changed")
        self.assertIn("def convert", diff)
        self.assertNotIn("def deliver", diff)

    async def test_renamed_dependency_notice_includes_new_definition(self):
        case = CASES_BY_ID["phone2numeric__rename"]
        output = await replay(case, "symbol")
        self.assertEqual(output["checkpoint"]["reason"], "tracked_entry_changed")
        self.assertIn("-def phone2numeric(", output["checkpoint"]["change"])
        self.assertIn("+def phone2numeric_v2(", output["checkpoint"]["change"])
        self.assertTrue(output["gate_attempts"][0]["passed"])

    def test_combined_change_requires_the_new_name_and_unwrapping(self):
        case = CASES_BY_ID["version_major__rename-and-wrap"]
        old_name_only = replace(case.expected, function=case.helper.target)
        no_unwrap = replace(case.expected, unwrap=False)
        self.assertFalse(acceptance(case, old_name_only.payload())["passed"])
        self.assertFalse(acceptance(case, no_unwrap.payload())["passed"])

    def test_module_updates_and_indirect_calls_fall_back(self):
        fixtures = {
            "get_text_list__unrelated-module-constant": "module_context_changed",
            "base36_to_int__equivalent-indirect-helper": "indirect_call_requires_full_diff",
            "capfirst__identity-decorator": "decorator_requires_full_diff",
        }
        for key, reason in fixtures.items():
            with self.subTest(case=key):
                case = CASES_BY_ID[key]
                diff, actual_reason = notification(case.before, case.after, "hybrid", case.helper.target)
                self.assertEqual(actual_reason, reason)
                self.assertIsNotNone(diff)

    async def test_checkpoint_requires_valid_draft_and_replays_one_notice(self):
        case = CASES_BY_ID["slugify__signature"]
        tool = BeforeWrite(case, "symbol")
        invalid = CallPlan("__import__").payload()
        self.assertIn("error", json.loads(await tool.execute_with_runtime(invalid, None)))
        self.assertIsNone(tool.event)
        first = await tool.execute_with_runtime(case.helper.baseline.payload(), None)
        second = await tool.execute_with_runtime(case.expected.payload(), None)
        self.assertEqual(first, second)
        self.assertEqual(tool.event["draft"], case.helper.baseline.payload())

    async def test_missed_checkpoint_cannot_pass(self):
        case = CASES_BY_ID["phone2numeric__unchanged"]
        ctx = SimpleNamespace(phase=AsyncMock(), agent=AsyncMock(return_value=case.helper.baseline.payload()))
        output = await dependency_workflow(ctx, {"case": case.id, "arm": "symbol"})
        self.assertFalse(output["passed"])
        self.assertEqual(output["gate_attempts"], [])

    async def test_reviewer_only_handles_ambiguous_changes(self):
        direct = await replay(CASES_BY_ID["slugify__signature"], "hybrid")
        self.assertTrue(direct["notified"])
        self.assertEqual(direct["checkpoint"]["reason"], "tracked_signature_changed")
        self.assertNotIn("review", direct["checkpoint"])
        refactor = await replay(CASES_BY_ID["slugify__equivalent-refactor"], "hybrid")
        self.assertFalse(refactor["notified"])
        self.assertEqual(refactor["checkpoint"]["review"]["verdict"], "skip")
        self.assertIn("formatted = result", refactor["checkpoint"]["review_diff"])
        semantic = await replay(CASES_BY_ID["base36_to_int__rettype"], "hybrid")
        self.assertTrue(semantic["notified"])
        self.assertEqual(semantic["checkpoint"]["review"]["verdict"], "notify")

    async def test_uncertain_or_missing_review_keeps_the_notice(self):
        case = CASES_BY_ID["slugify__equivalent-refactor"]
        uncertain = await replay(case, "hybrid", review_verdict="uncertain")
        self.assertTrue(uncertain["notified"])
        self.assertTrue(uncertain["checkpoint"]["review"]["fallback"])
        for invalid in (None, {"verdict": "skip", "reason": 42}, {"reason": "Missing verdict."}):
            with self.subTest(invalid=invalid):
                tool = BeforeWrite(case, "hybrid", SimpleNamespace(agent=AsyncMock(return_value=invalid)))
                reply = await tool.execute_with_runtime(case.helper.baseline.payload(), None)
                self.assertIn("change", json.loads(reply))
                self.assertTrue(tool.event["review"]["fallback"])

    async def test_bad_skip_is_caught_by_the_common_gate(self):
        output = await replay(CASES_BY_ID["base36_to_int__rettype"], "hybrid", review_verdict="skip")
        self.assertFalse(output["notified"])
        self.assertFalse(output["gate_attempts"][0]["passed"])
        self.assertEqual(output["repair_sessions"], 1)
        self.assertTrue(output["passed"])

    async def test_review_only_scores_a_wrong_verdict_without_exposing_the_label(self):
        ctx = SimpleNamespace(phase=AsyncMock(), agent=AsyncMock(
            return_value={"verdict": "skip", "reason": "Missed the wrapped return value."},
        ))
        case = CASES_BY_ID["base36_to_int__rettype"]
        output = await dependency_workflow(ctx, {"case": case.id, "arm": "review-only"})
        self.assertEqual(output["expected"], "notify")
        self.assertFalse(output["correct"])
        self.assertFalse(output["draft_gate"]["passed"])
        prompt = ctx.agent.await_args.args[0]
        self.assertIn("return base36_to_int(", prompt)
        self.assertIn('+    return {"value": result}', prompt)
        self.assertNotIn(case.id, prompt)
        summary = summarize([{"arm": "review-only", "output": output, "tokens": None, "elapsed_s": None}])
        self.assertEqual(summary["review-only"]["missed"], 1)

    async def test_all_four_policies_replay_through_open_collab(self):
        rows = []
        for case in CASES:
            for arm in STRATEGIES:
                output = await replay(case, arm)
                self.assertTrue(output["passed"], output)
                self.assertEqual(output["gate_attempts"][-1]["verified_revision"],
                                 1 if case.before == case.after else 2)
                rows.append({"arm": arm, "tokens": None, "elapsed_s": None, "output": output})
        summary = summarize(rows)
        fields = ("early_notices", "irrelevant_notices", "relevant_changes_without_early_notice",
                  "first_pass", "repair_sessions", "final_pass")
        self.assertEqual(tuple(summary["late"][field] for field in fields), (0, 0, 100, 100, 100, 200))
        self.assertEqual(tuple(summary["file"][field] for field in fields), (199, 99, 0, 200, 0, 200))
        self.assertEqual(tuple(summary["symbol"][field] for field in fields), (160, 60, 0, 200, 0, 200))
        self.assertEqual(tuple(summary["hybrid"][field] for field in fields), (140, 40, 0, 200, 0, 200))
        self.assertEqual(summary["hybrid"]["impact_reviews"], 60)
