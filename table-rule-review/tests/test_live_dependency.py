import asyncio
import json
from pathlib import Path
import subprocess
import tempfile

from live_dependency import changed_function_diffs, live_dependency
from three_file import A_V2, CASES
from three_file_cases import consumer


def run_case(case_name, *, latest=None, rename_pairs=None, expected_renames=(), first_code=None, repair_code=None):
    case = CASES[case_name]
    latest = latest or case.v3 or A_V2
    rename_pairs = case.rename_pairs if rename_pairs is None else rename_pairs
    with tempfile.TemporaryDirectory() as work:
        root = Path(work)

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=root, text=True, stderr=subprocess.STDOUT)

        git("init", "-q")
        for name, data in (("a.py", A_V2), ("b.py", consumer("b", "bump", "bump(value)")), ("c.py", "")):
            (root / name).write_text(data, encoding="utf-8")
        git("add", ".")
        git("-c", "user.name=Experiment", "-c", "user.email=test@example.invalid", "commit", "-qm", "Start")
        old_commit = git("rev-parse", "HEAD").strip()

        class ScriptedContext:
            repair_tokens = 0

            def tokens_spent(self):
                return self.repair_tokens

            async def agent(self, prompt, *, label, tools, **kwargs):
                if label == "live-c-repair":
                    assert not self.repair_tokens, "The workflow attempted more than one repair"
                    assert first_code is not None and first_code in prompt
                    assert git("show", "HEAD:a.py") == latest
                    assert '"input": -2, "expected": 8, "actual": 13' in prompt
                    assert "bump_v3" not in prompt
                    self.repair_tokens = 321
                    return {"code": repair_code} if repair_code is not None else None
                assert label == "live-c"
                assert "renamed_functions" not in prompt
                assert (root / "a.py").read_text(encoding="utf-8") == A_V2
                assert git("rev-parse", "HEAD").strip() == old_commit
                (root / "c.py").write_text("# unfinished\n", encoding="utf-8")
                response = json.loads(await tools[0].execute_with_runtime({"functions": ["read_value"]}, None))
                assert git("rev-parse", "HEAD").strip() != old_commit
                assert git("log", "-1", "--format=%an").strip() == "B"
                assert git("show", "HEAD:c.py") == ""
                assert git("show", "HEAD:a.py") == latest
                assert set(response.get("changed_functions", {})) == ({"read_value"} if case.breaks_draft else set())
                for old, new in rename_pairs:
                    assert f"OpenCollab-Rename: {old} -> {new}" in git("log", "-1", "--format=%B")
                renames = response.get("renamed_functions", {})
                assert {old: item["new_name"] for old, item in renames.items()} == dict(expected_renames)
                if expected_renames:
                    assert "new_name" in response["message"]
                else:
                    assert response["message"] == "继续完成 c.py。"
                for old, new in expected_renames:
                    assert f"+def {new}(" in renames[old]["diff"]
                assert "bump_v3" not in json.dumps(response)
                return {"code": first_code if first_code is not None else case.c}

        return asyncio.run(live_dependency(ScriptedContext(), {
            "workspace": str(root), "old_a": A_V2, "new_a": latest, "new_b": case.b,
            "starting_intent": case.c_draft_task, "rename_pairs": rename_pairs,
        }))


def test_b_commit_sends_only_the_changed_function_during_the_c_session():
    result = run_case("edge-behavior-minus-two")
    assert result["notified"]
    assert result["changed_functions"] == ["read_value"]
    assert [event["event"] for event in result["events"]] == [
        "c_started", "c_registered_calls", "b_published", "notice_decided", "c_finished", "c_verified",
    ]
    assert result["events"][2]["c_active"]
    assert result["code"] == CASES["edge-behavior-minus-two"].c
    assert not result["verification"]["repair_attempted"]


def test_b_commit_has_no_notice_for_an_unrelated_function_change():
    result = run_case("b-only")
    assert result["registered"] and not result["notified"]
    assert result["changed_functions"] == []
    assert result["b_function_changes"]["a.py"]["bump"]["kind"] == "modified"
    assert changed_function_diffs(A_V2, CASES["b-only"].v3, ["read_value"]) == {}


def test_b_commit_sends_the_declared_replacement_only_for_the_registered_function():
    result = run_case("rename", rename_pairs=(("read_value", "read_current"), ("bump", "bump_v3")),
                      expected_renames=(("read_value", "read_current"),))
    assert result["changed_functions"] == ["read_value"]
    assert result["renamed_functions"] == {"read_value": "read_current"}
    assert result["b_function_changes"]["a.py"]["read_value"]["kind"] == "removed"
    assert result["b_function_changes"]["a.py"]["read_current"]["kind"] == "added"


def test_b_commit_does_not_guess_a_replacement_for_an_undeclared_removal():
    result = run_case("rename", rename_pairs=())
    assert result["changed_functions"] == ["read_value"]
    assert result["renamed_functions"] == {}


def test_function_audit_records_each_file_separately_from_c_notifications():
    result = run_case("required-keyword")
    assert set(result["b_function_changes"]) == {"a.py", "b.py"}
    assert result["b_function_changes"]["a.py"]["read_value"]["kind"] == "modified"
    assert result["b_function_changes"]["b.py"]["produce_b"]["kind"] == "modified"
    assert result["c_function_changes"]["c.py"]["produce_c"]["kind"] == "added"
    assert result["changed_functions"] == ["read_value"]


def test_failed_public_check_sends_the_observed_result_and_accepts_one_repair():
    case = CASES["edge-behavior-minus-two"]
    result = run_case("edge-behavior-minus-two", first_code=case.c_draft, repair_code=case.c)
    assert result["code"] == case.c
    assert result["verification"]["initial_failures"] == [{"input": -2, "expected": 8, "actual": 13}]
    assert result["verification"]["final_failures"] == []
    assert result["verification"]["repair_tokens"] == 321


def test_still_failing_after_repair_ends_without_another_model_call():
    case = CASES["edge-behavior-minus-two"]
    result = run_case("edge-behavior-minus-two", first_code=case.c_draft, repair_code=case.c_draft)
    assert result["verification"]["repair_attempted"]
    assert result["verification"]["final_failures"] == result["verification"]["initial_failures"]
    assert [event["event"] for event in result["events"]].count("c_repair_started") == 1
