"""Run one comparison arm inside the experiment's Linux namespace."""

import asyncio
import json
import os
import subprocess
import sys
from pathlib import Path
from time import perf_counter

from opencollab import OpenCollab, __version__
from opencollab.adapters.env import LocalEnvironment

ANALYST_REVIEW = """

When a Tester PASS reaches your inbox, perform one independent acceptance
review of that exact full SHA before delivery. This is the delivery rule
for a visible PASS. Check the user's required behavior, especially inputs
where the upstream change can alter the downstream result. Derive expected
values from the task and verify them on the candidate's files. You can use
git archive to examine and test the candidate in a temporary directory.
If it satisfies the task, message Tester with summary APPROVE <full SHA>.
If it fails, message Coder with summary REVIEW_FAIL <full SHA> and precise
evidence about what to fix. Finish your turn while awaiting a new candidate.
The runner performs the final public verification and checkout on approval.
"""


def ablation_team_config():
    import yaml

    config = yaml.safe_load(Path("/config/team.collab.yaml").read_text(encoding="utf-8"))
    config["roles"]["analyst"]["prompt"] += ANALYST_REVIEW
    target = Path("/run/ablation-team.yaml")
    target.write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    return target


def ablation_gate(root, checks, requires_review):
    from opencollab.application.scheduler_types import TeamMessageDecision
    from verified_delivery import VerifiedTeamDelivery, handoff_sha

    class DeliveryStudy(VerifiedTeamDelivery):
        pending = None
        first_candidate = None

        def __init__(self, root, checks):
            super().__init__(root, checks)
            self.analyst_decisions = []
            self.rejected = set()

        async def __call__(self, sender, recipient, summary, content):
            if (sender, recipient) == ("tester", "analyst"):
                sha = handoff_sha("PASS", summary, content)
                if sha and sha == self.candidate:
                    if sha in self.rejected:
                        return TeamMessageDecision("The Analyst rejected this candidate. A new commit is required.")
                    if self.first_candidate is None:
                        try:
                            source = self.git("show", f"{sha}:c.py").decode("utf-8", errors="replace")
                        except (OSError, ValueError, subprocess.SubprocessError):
                            return TeamMessageDecision("Could not read c.py in the candidate commit.")
                        self.first_candidate = {"sha": sha, "c": source}
                    if requires_review:
                        if self.pending == sha:
                            return TeamMessageDecision("An independent review is already pending for this candidate.")
                        self.pending = sha
                        return None
            if requires_review and sender == "analyst":
                if recipient == "tester" and (sha := handoff_sha("APPROVE", summary, content)):
                    if sha != self.pending or sha != self.candidate:
                        return TeamMessageDecision("Error: Approval must match the latest Tester PASS.")
                    failure = await self.verify_and_adopt(sha)
                    self.analyst_decisions.append({"decision": "approve", "sha": sha, "failure": failure})
                    if failure:
                        return TeamMessageDecision(f"Error: {failure} Ask Coder for a corrected candidate.")
                    self.delivered = sha
                    return TeamMessageDecision("Approved and delivered.", f"Delivered verified commit {sha}.")
                if recipient == "coder" and (sha := handoff_sha("REVIEW_FAIL", summary, content)):
                    if sha != self.pending or sha != self.candidate:
                        return TeamMessageDecision("Error: A rejection must match the latest Tester PASS.")
                    self.analyst_decisions.append({"decision": "reject", "sha": sha, "reason": content})
                    self.rejected.add(sha)
                    self.pending = None
            return await super().__call__(sender, recipient, summary, content)

    return DeliveryStudy(root, checks)


async def external_checkpoint(ctx, inputs):
    from three_file import CODE
    from workflow import notification

    await ctx.phase("c-checkpoint")
    before, latest, draft = (inputs[name] for name in ("before", "latest", "draft"))
    diff, reason = notification(before, latest, "symbol", inputs["helper"])
    final = draft
    if diff:
        prompt = (
            f"{inputs['task']}\n你负责检查 c.py 草稿。请根据上游差异审查草稿，必要时更新。"
            "用 structured_output 提交完整 c.py，保留原来的下游函数名和任务行为。"
            f"\n草稿：\n{draft}\n上游变更：\n{diff}"
        )
        answer = await ctx.agent(prompt, schema=CODE, label="c_revise", thinking=False, budget=7000)
        final = (answer or {}).get("code", "")
    return {"files": {"c.py": final}, "notified": bool(diff), "reason": reason, "diff": diff}


async def main():
    request = json.load(sys.stdin)
    root = Path("/run/task")
    client = OpenCollab(root, environment=LocalEnvironment(str(root)), **request["client"])
    options = {"budget": request["budget"], "timeout": request["timeout"], "artifacts": "/run/trace"}
    started = perf_counter()
    arm = request["arm"]
    delivery = None
    if arm in {"original-team", "updated-team", "direct-ablation", "review-ablation"}:
        goal = request["goal"]
        team_config = "/config/team.collab.yaml"
        if arm != "original-team":
            from verified_delivery import VerifiedTeamDelivery

            if arm == "updated-team":
                delivery = VerifiedTeamDelivery(root, request["team_checks"])
            else:
                team_config = ablation_team_config()
                delivery = ablation_gate(root, request["team_checks"], requires_review=arm == "review-ablation")
            options.update(team_message_handler=delivery, seat_budget="shared")
            goal += (
                "\nCoder 将完整候选提交 SHA 用 CANDIDATE 告知 Analyst。"
                "Tester 在该提交运行公开测试并按任务检查相关边界，确认通过后用 PASS <完整 SHA> 告知 Analyst。"
            )
            goal += "程序会核对并自动交付同一提交。" if arm == "updated-team" else "程序在交付时核对同一提交。"
        result = await client.team(
            goal, config=team_config, prebuild_team=True,
            use_worktrees=True, serialize_turns=True, allow_unisolated_shell=True, **options,
        )
        checkpoint = None
    else:
        sys.path.insert(0, "/project")
        from three_file import apply_policy

        inputs = request["checkpoint_inputs"]
        flow = external_checkpoint if inputs.get("helper") else apply_policy
        result = await client.workflow(flow, inputs, limit_mode="explicit", **options)
        checkpoint = result.output if isinstance(result.output, dict) else {}
        final = checkpoint.get("files", {}).get("c.py")
        if isinstance(final, str):
            (root / "c.py").write_text(final, encoding="utf-8")

    output = {
        "status": str(result.status), "reason": result.reason, "tokens": result.tokens,
        "elapsed_s": round(perf_counter() - started, 3), "failures": result.agent_failures,
        "opencollab": __version__,
    }
    if checkpoint is not None:
        output["checkpoint"] = {key: checkpoint.get(key) for key in ("notified", "reason", "diff")}
    if delivery is not None:
        output["verified_commit"] = delivery.delivered
        if result.status == "completed" and delivery.delivered is None:
            output.update(status="stopped", reason="No candidate passed verified delivery")
        if arm in {"direct-ablation", "review-ablation"}:
            output["first_candidate"] = delivery.first_candidate
            output["analyst_decisions"] = delivery.analyst_decisions
    temporary = Path("/run/result.tmp")
    temporary.write_text(json.dumps(output, default=str, ensure_ascii=False), encoding="utf-8")
    os.replace(temporary, "/run/result.json")


if __name__ == "__main__":
    asyncio.run(main())
