"""Role declarations compose with context policy and per-run identity."""

from __future__ import annotations

import asyncio
import json
import subprocess

import pytest

from opencollab import OpenCollab
from opencollab.adapters.llm.types import LLMResponse, Usage
from opencollab.application.scheduler import Scheduler
from opencollab.application.scheduler_types import TeamMessageDecision
from opencollab.bootstrap import container


@pytest.mark.parametrize("use_worktrees", [False, True])
async def test_verified_team_delivery_ends_both_turns_without_a_followup_call(
    tmp_path, monkeypatch, use_worktrees,
):
    calls = []

    def tool(call_id, name, arguments):
        return {"id": call_id, "type": "function", "function": {"name": name, "arguments": json.dumps(arguments)}}

    class OfflineLLM:
        def __init__(self, *, model, **kwargs):
            self.model = model

        def context_window(self):
            return 200_000

        async def close(self):
            pass

        async def complete(self, messages, **kwargs):
            assert self.model not in calls, "a settled turn called the model again"
            calls.append(self.model)
            if self.model == "analyst-model":
                request = {"to_role": "tester", "summary": "check", "content": "run it"}
                tools = [tool("request", "message_agent", request),
                         tool("waiting", "submit", {"summary": "Waiting for verification"})]
            else:
                verdict = {"to_role": "analyst", "summary": "PASS", "content": "Checks passed"}
                tools = [tool("result", "message_agent", verdict), tool("duplicate", "message_agent", verdict)]
                if use_worktrees:
                    progress = {"to_role": "analyst", "summary": "Progress", "content": "Evidence prepared"}
                    tools[:0] = [
                        tool("write", "file_write", {
                            "path": "evidence.txt", "mode": "create", "content": "verified\n",
                        }),
                        tool("progress", "message_agent", progress),
                    ]
            return LLMResponse(
                tool_calls=tools, usage=Usage(input_tokens=10, output_tokens=5), finish_reason="tool_calls",
            )

    observed = []

    async def handler(sender, recipient, summary, content):
        if (sender, recipient, summary) == ("tester", "analyst", "PASS"):
            observed.append(content)
            return TeamMessageDecision("Delivery accepted.", "Verified commit delivered")
        return None

    monkeypatch.setattr(container, "LLMClient", OfflineLLM)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    if use_worktrees:
        def git(*args):
            return subprocess.check_output(["git", "-C", str(workspace), *args], text=True)

        git("init", "-q")
        git("config", "user.name", "OpenCollab Tests")
        git("config", "user.email", "tests@example.invalid")
        git("config", "commit.gpgsign", "false")
        git("commit", "-qm", "base", "--allow-empty")
        original = Scheduler._append_worktree_diff

        async def capture_diff(self, env, result, *, aid, role):
            if role == "tester":
                # Let the queued Analyst turn exit while Tester still owns its worktree.
                await asyncio.sleep(0.1)
            return await original(self, env, result, aid=aid, role=role)

        monkeypatch.setattr(Scheduler, "_append_worktree_diff", capture_diff)

    team_file = tmp_path / "team.yaml"
    team_file.write_text(
        "entry: analyst\nroles:\n  analyst:\n    prompt: Coordinate.\n    model: analyst-model\n"
        "    tools: [message_agent, submit]\n  tester:\n    prompt: Verify.\n    model: tester-model\n"
        "    tools: [file_write, message_agent]\ntopology:\n  analyst: [tester]\n  tester: [analyst]\n",
        encoding="utf-8",
    )
    artifacts = tmp_path / "artifacts"
    result = await OpenCollab(workspace).team(
        "Verify the candidate.", config=team_file, prebuild_team=True, use_worktrees=use_worktrees,
        serialize_turns=True, team_message_handler=handler, max_steps=5, timeout=10,
        trace=True, artifacts=artifacts,
    )
    assert result.status == "completed", result.reason
    assert result.output == "Verified commit delivered"
    assert calls == ["analyst-model", "tester-model"]
    assert observed == ["Checks passed"]
    assert result.tokens == 30
    if use_worktrees:
        records = [json.loads(line) for line in (artifacts / "trajectory.jsonl").read_text().splitlines()]
        accepted_step = next(row["step"] for row in records if row["type"] == "message_handled")
        recorded_changes = [row["payload"] for row in records
                            if row["type"] == "worktree_changes" and row["step"] > accepted_step]
        assert any(
            row["role"] == "tester" and any(file["path"] == "evidence.txt" for file in row["files"])
            for row in recorded_changes
        )
        assert git("worktree", "list", "--porcelain").count("worktree ") == 1


@pytest.mark.parametrize("declared_budget", [False, True], ids=["shared", "per-role"])
async def test_team_budget_and_models_preserve_context_and_run_identity(
    tmp_path, monkeypatch, declared_budget,
):
    calls = []

    class OfflineLLM:
        def __init__(self, *, model, **kwargs):
            self.model = model
            self.turn = 0

        def context_window(self):
            return 200_000

        async def close(self):
            pass

        async def complete(self, messages, **kwargs):
            self.turn += 1
            calls.append(self.model)
            usage = Usage(input_tokens=10, output_tokens=5)
            if self.model == "lead-model" and self.turn == 1:
                return LLMResponse(
                    tool_calls=[{
                        "id": "handoff", "type": "function",
                        "function": {
                            "name": "message_agent",
                            "arguments": json.dumps({
                                "to_aid": 1, "summary": "check", "content": "Reply when ready.",
                            }),
                        },
                    }],
                    usage=usage, finish_reason="tool_calls",
                )
            return LLMResponse(content="finished", usage=usage, finish_reason="stop")

    monkeypatch.setattr(container, "LLMClient", OfflineLLM)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    team_file = tmp_path / "team.yaml"
    default_budget = "budget: {tokens: 30000}\n" if declared_budget else ""
    lead_budget = "    budget: {tokens: 45000}\n" if declared_budget else ""
    team_file.write_text(
        "entry: lead\ncontext: no_history_compaction\n" + default_budget
        + "roles:\n  lead:\n    prompt: Lead the handoff.\n"
        + "    model: lead-model\n    tools: [message_agent]\n" + lead_budget
        + "  coder:\n    prompt: Reply to the lead.\n    tools: []\n"
        + "topology:\n  lead: [coder]\n  coder: []\n",
        encoding="utf-8",
    )
    artifacts = tmp_path / "artifacts"
    client = OpenCollab(workspace, model="fallback-model", config={"budget": 90_000})
    result = await client.team(
        "Ask the coder to check the handoff.", config=team_file,
        artifacts=artifacts, prebuild_team=True, serialize_turns=True,
        use_worktrees=False, max_steps=8, timeout=5,
    )

    assert result.status == "completed", result.reason
    assert {"lead-model", "fallback-model"} <= set(calls)
    records = [json.loads(line) for line in (artifacts / "trajectory.jsonl").read_text().splitlines()]
    manifest = json.loads((artifacts / "team.json").read_text())
    run_id = result.metrics["run_id"]
    assert run_id.startswith("team-")
    assert {record["run_id"] for record in records} == {run_id}
    assert manifest["run_id"] == run_id
    declaration = next(record["payload"] for record in records if record["type"] == "assigned.topology_nodes")
    nodes = {node["role"]: node for node in declaration["nodes"]}
    assert {role: node["model"] for role, node in nodes.items()} == {
        "lead": "lead-model", "coder": "fallback-model",
    }
    assert declaration["budget_source"] == ("team_file" if declared_budget else "shared_rule")
    if declared_budget:
        assert declaration["seat_budget"] == "role"
        assert {role: node["token_allowance"] for role, node in nodes.items()} == {
            "lead": 45_000, "coder": 30_000,
        }
    else:
        assert declaration["seat_budget"] == "shared"
        assert nodes["lead"]["token_allowance"] == nodes["coder"]["token_allowance"] == 90_000
    policies = [record["payload"] for record in records if record["type"] == "session.history_compaction"]
    assert len(policies) >= 2
    assert all(policy["context_policy"] == "no_history_compaction" for policy in policies)
