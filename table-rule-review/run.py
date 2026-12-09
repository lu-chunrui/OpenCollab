"""Run the dependency notification workflow in offline replay or with DeepSeek."""

import argparse
import asyncio
import json
from pathlib import Path
import platform
from statistics import median
from time import perf_counter
from types import SimpleNamespace

from opencollab import __version__ as opencollab_version
from opencollab.application.workflow import WorkflowContext

from cases import CASES_BY_ID, DATASET
from workflow import CONCURRENCY, STRATEGIES, TIMEOUT, TOTAL_BUDGET, dependency_workflow


class ReplaySession:
    """Use predetermined decisions to exercise the actual workflow without an API."""

    used_tokens = 0

    def __init__(self, case, options, review_verdict):
        self.case = case
        self.label = options["label"]
        self.tools = {tool.name: tool for tool in options["tools"]}
        self.review_verdict = review_verdict
        self.state = SimpleNamespace(messages=[])

    async def add_user_message(self, prompt):
        self.state.messages.append({"role": "user", "content": prompt})

    async def run_loop(self, cancel_event=None):
        if self.label == "impact_review":
            verdict = self.review_verdict or ("notify" if self.case.requires_revision else "skip")
            payload = {"verdict": verdict, "reason": "Scripted verdict from the replay fixture."}
        elif self.label == "repair":
            payload = self.case.expected.payload()
        else:
            payload = self.case.helper.baseline.payload()
            reply = json.loads(await self.tools["before_write"].execute_with_runtime(payload, None))
            if "change" in reply:
                payload = self.case.expected.payload()
        return await self.tools["structured_output"].execute_with_runtime(payload, None)


class ReplayFactory:
    def __init__(self, case, review_verdict):
        self.case = case
        self.review_verdict = review_verdict

    def build_workflow_session(self, **options):
        return ReplaySession(self.case, options, self.review_verdict)


async def replay(case, arm, *, review_verdict=None):
    context = WorkflowContext(ReplayFactory(case, review_verdict), budget_total=TOTAL_BUDGET,
                              max_concurrency=CONCURRENCY, limit_mode="explicit")
    return await asyncio.wait_for(dependency_workflow(context, {"case": case.id, "arm": arm}), TIMEOUT)


def summarize(rows):
    summary = {}
    for arm in dict.fromkeys(row["arm"] for row in rows):
        group = [row for row in rows if row["arm"] == arm]
        outputs = [row["output"] or {} for row in group]
        elapsed = [row["elapsed_s"] for row in group if row["elapsed_s"] is not None]
        tokens = [row["tokens"] for row in group if row["tokens"] is not None]
        counts = {"runs": len(group), "no_result": sum(not output for output in outputs),
                  "median_elapsed_s": median(elapsed) if elapsed else None,
                  "median_tokens": median(tokens) if tokens else None}
        if arm == "review-only":
            reviews = [output for output in outputs if "review" in output]
            counts.update(
                correct=sum(output["correct"] for output in reviews),
                missed=sum(output["expected"] == "notify" and output["review"]["verdict"] == "skip" for output in reviews),
                unnecessary=sum(output["expected"] == "skip" and output["review"]["verdict"] == "notify" for output in reviews),
                uncertain=sum(output["review"]["verdict"] == "uncertain" for output in reviews),
            )
        else:
            checkpoints = [output for output in outputs if output.get("checkpoint") is not None]
            counts.update(
                reached_checkpoint=len(checkpoints),
                early_notices=sum(output["notified"] for output in checkpoints),
                irrelevant_notices=sum(output["notified"] and not output["requires_revision"] for output in checkpoints),
                relevant_changes_without_early_notice=sum(
                    not output["notified"] and output["requires_revision"] for output in checkpoints
                ),
                impact_reviews=sum("review" in output["checkpoint"] for output in checkpoints),
                first_pass=sum(bool(next(iter(output.get("gate_attempts", [])), {}).get("passed")) for output in outputs),
                repair_sessions=sum(output.get("repair_sessions", 0) for output in outputs),
                final_pass=sum(output.get("passed", False) for output in outputs),
            )
        summary[arm] = counts
    return summary


async def run(args):
    model = None
    if args.live:
        from model import Model

        model = Model()
    arms = STRATEGIES if args.compare else ("review-only" if args.review_only else "hybrid",)
    case_ids = args.case or list(CASES_BY_ID)
    rows = []
    for repeat in range(1, args.repeats + 1):
        offset = (repeat - 1) % len(arms)
        for case_id in case_ids:
            for arm in arms[offset:] + arms[:offset]:
                if model is None:
                    output = await replay(CASES_BY_ID[case_id], arm)
                    record = {"status": "completed", "output": output, "tokens": None, "elapsed_s": None}
                else:
                    start = perf_counter()
                    record = await model.run(dependency_workflow, {"case": case_id, "arm": arm})
                    record["elapsed_s"] = round(perf_counter() - start, 3)
                rows.append({"case": case_id, "source_id": CASES_BY_ID[case_id].source_id,
                             "arm": arm, "repeat": repeat, **record})
    return {
        "settings": {"dataset": DATASET, "mode": "live" if model else "replay", "model": model.model if model else None,
                     "opencollab": opencollab_version, "python": platform.python_version(),
                     "budget": TOTAL_BUDGET, "timeout_s": TIMEOUT, "repeats": args.repeats,
                     "cases": case_ids, "strategies": arms},
        "summary": summarize(rows), "runs": rows,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", nargs="+", choices=CASES_BY_ID)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--compare", action="store_true", help="Compare all four notification policies")
    mode.add_argument("--review-only", action="store_true", help="Ask the reviewer to judge each fixed v1 draft")
    parser.add_argument("--live", action="store_true", help="Call DeepSeek instead of using the offline replay")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--output", type=Path, help="Save settings, summary and all results to a new JSON file")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("--repeats must be at least one")
    if args.case and len(set(args.case)) != len(args.case):
        parser.error("Duplicate cases are not permitted")
    if args.output and (args.output.exists() or not args.output.parent.is_dir()):
        parser.error("--output must be a new file in an existing directory")
    report = asyncio.run(run(args))
    if args.output:
        with args.output.open("x", encoding="utf-8") as stream:
            json.dump(report, stream, ensure_ascii=False, indent=2)
            stream.write("\n")
    if args.review_only or args.case:
        for row in report["runs"]:
            output = row["output"] or {}
            checkpoint = output.get("checkpoint") or {}
            review = output.get("review") or checkpoint.get("review")
            outcome = row.get("reason") or row["status"]
            if "passed" in output:
                outcome = f"notified={output['notified']}, passed={output['passed']}, reason={checkpoint.get('reason')}"
            if review:
                outcome = f"{outcome} | {review['verdict']}: {review['reason']}"
            print(f"{row['case']} [{row['arm']} #{row['repeat']}] {outcome}")
    print(json.dumps(report["summary"], indent=2))


if __name__ == "__main__":
    main()
