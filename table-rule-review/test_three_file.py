import unittest
from collections import Counter

from three_file import (A_V2, BENCHMARK_CASES, CASES, POLICIES, apply_policy, check,
                        check_update, draft_notification, execute, prepare, single_agent, summarize)


class ThreeFileTest(unittest.IsolatedAsyncioTestCase):
    def test_cannot_execute_imports_outside_the_checked_upstream_module(self):
        outcome = check(A_V2, "from pathlib import Path\n\ndef produce_c(value):\n    return value\n", "c", 10)
        self.assertFalse(outcome["passed"])

    async def ready(self, case_id):
        result = await execute(None, CASES[case_id], prepare, {"case": case_id})
        self.assertEqual(result["output"]["status"], "ready")
        return result["output"]

    async def test_return_shape_breaks_old_c_and_impact_notice_repairs_it(self):
        case_id = "return-shape"
        setup = await self.ready(case_id)
        self.assertTrue(setup["b_check"]["passed"])
        self.assertTrue(setup["c_on_v2"]["passed"])
        self.assertFalse(setup["c_on_latest"]["passed"])
        self.assertEqual(setup["revision"], 3)
        outcomes = {}
        for policy in POLICIES:
            outcome = (await execute(None, CASES[case_id], apply_policy, {"setup": setup, "policy": policy}))["output"]
            self.assertEqual(outcome["files"]["a.py"], setup["files"]["a.py"])
            self.assertEqual(outcome["files"]["b.py"], setup["files"]["b.py"])
            outcomes[policy] = outcome
        self.assertFalse(outcomes["late"]["passed"])
        self.assertTrue(outcomes["impact"]["passed"])
        self.assertIn('["base"]', outcomes["impact"]["files"]["c.py"])

    async def test_b_only_change_does_not_restart_c_under_impact_policy(self):
        case_id = "b-only"
        setup = await self.ready(case_id)
        self.assertEqual(setup["revision"], 3)
        for policy, notified in (("always", True), ("impact", False)):
            outcome = (await execute(None, CASES[case_id], apply_policy, {"setup": setup, "policy": policy}))["output"]
            self.assertIs(outcome["notified"], notified)
            self.assertTrue(outcome["passed"])
            self.assertEqual(outcome["files"]["c.py"], setup["files"]["c.draft.py"])

    async def test_draft_impact_repairs_a_change_to_the_second_dependency(self):
        case_id = "dual-dependency-uplift"
        case = CASES[case_id]
        setup = await self.ready(case_id)
        old = (await execute(None, case, apply_policy, {"setup": setup, "policy": "impact"}))["output"]
        improved = (await execute(None, case, apply_policy, {"setup": setup, "policy": "draft-impact"}))["output"]
        self.assertTrue(old["missed_notice"])
        self.assertFalse(old["passed"])
        self.assertEqual(improved["tracked_helpers"], ["bump", "read_value"])
        self.assertTrue(improved["notified"])
        self.assertTrue(improved["passed"])

    def test_draft_impact_skips_an_import_that_is_not_called(self):
        case = CASES["b-only"]
        draft = case.c_draft.replace("from a import read_value", "from a import read_value, bump")
        self.assertEqual(draft_notification(A_V2, case.v3, draft), (None, "no_draft_dependency_changed", ["read_value"]))

    def test_b_update_must_actually_trigger_the_selected_case(self):
        case = CASES["branch-equivalent-negative"]
        only_bump_changed = A_V2.replace("return value + 1\n", f"return value + {case.expected_increment}\n")
        self.assertTrue(check_update(case, A_V2, case.v3)["passed"])
        self.assertFalse(check_update(case, A_V2, only_bump_changed)["passed"])

    async def test_single_agent_uses_the_same_acceptance_rules(self):
        for case_id in BENCHMARK_CASES:
            with self.subTest(case=case_id):
                case = CASES[case_id]
                result = await execute(None, case, single_agent, {"case": case_id})
                self.assertTrue(result["output"]["passed"], result)

    async def test_full_replay_policy_comparison(self):
        families = Counter(case.family for case in CASES.values())
        self.assertEqual(len(families), 12)
        self.assertEqual(set(families.values()), {5})
        rows = []
        for case_id, case in CASES.items():
            with self.subTest(case=case_id):
                setup = await self.ready(case_id)
                self.assertTrue(setup["b_check"]["passed"])
                self.assertTrue(setup["c_on_v2"]["passed"])
                self.assertEqual(setup["revision"], 3 if case.v3 else 2)
                self.assertEqual(setup["c_on_latest"]["passed"], not case.breaks_draft)
                for policy in POLICIES:
                    result = await execute(None, case, apply_policy, {"setup": setup, "policy": policy})
                    rows.append({"case": case_id, "policy": policy, "result": result})
        stats = summarize(rows)
        self.assertEqual([stats[policy]["passed"] for policy in POLICIES], [28, 60, 56])
        self.assertEqual([stats[policy]["c_revision_sessions"] for policy in POLICIES], [0, 55, 41])
        self.assertEqual([stats[policy]["unnecessary_notices"] for policy in POLICIES], [0, 23, 13])
        self.assertEqual([stats[policy]["missed_notices"] for policy in POLICIES], [32, 0, 4])
        impact_misses = {
            row["case"] for row in rows
            if row["policy"] == "impact" and row["result"]["output"]["missed_notice"]
        }
        self.assertEqual(impact_misses, {
            "dual-dependency-uplift", "dual-dependency-discount",
            "dual-dependency-identity", "dual-dependency-large-offset",
        })
