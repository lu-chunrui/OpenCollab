import argparse
import asyncio
import json
import os
import platform
import sys
from collections import Counter
from pathlib import Path
from statistics import median
from time import perf_counter


async def measure(project, output, parallel):
    sys.path.insert(0, str(project))
    from cases import CASES_BY_ID, DATASET
    from model import Model
    from run import summarize
    from workflow import STRATEGIES, TIMEOUT, TOTAL_BUDGET, dependency_workflow
    from opencollab import __version__ as opencollab_version

    if len(CASES_BY_ID) != 200 or len(STRATEGIES) != 4:
        raise ValueError("Expected the 200-case, four-strategy benchmark")
    model = Model()
    jobs = []
    for index, case_id in enumerate(CASES_BY_ID):
        offset = index % len(STRATEGIES)
        arms = (*STRATEGIES[offset:], *STRATEGIES[:offset])
        jobs.extend((case_id, arm) for arm in arms)

    settings = {
        "dataset": DATASET, "mode": "live", "model": model.model,
        "opencollab": opencollab_version, "python": platform.python_version(),
        "budget": TOTAL_BUDGET, "timeout_s": TIMEOUT, "repeats": 1,
        "cases": list(CASES_BY_ID), "strategies": list(STRATEGIES),
        "max_parallel_workflows": parallel,
        "telemetry_scope": "Workflow wall time excluding queue; API prompt + completion tokens across all roles",
    }
    output.mkdir(parents=True, exist_ok=True)
    settings_path = output / "settings.json"
    if settings_path.exists():
        previous = json.loads(settings_path.read_text(encoding="utf-8"))
        if previous != settings:
            raise ValueError("Existing settings differ; choose a new output directory")
    else:
        settings_path.write_text(json.dumps(settings, ensure_ascii=False, indent=2), encoding="utf-8")

    journal = output / "runs.ndjson"
    rows = {}
    with journal.open("a+", encoding="utf-8") as log:
        log.seek(0)
        for line in log:
            row = json.loads(line)
            key = row["case"], row["arm"]
            if key in rows or key not in jobs:
                raise ValueError(f"Unexpected or duplicate journal row: {key}")
            rows[key] = row

        pending = iter(job for job in jobs if job not in rows)
        blocked = set()
        infra_errors = 0
        api_runs = sum(bool(row["requests"] and any("model" in event for event in row["requests"]))
                       for row in rows.values())

        async def worker():
            nonlocal api_runs, infra_errors
            for case, arm in pending:
                if blocked or (infra_errors >= parallel and api_runs == 0):
                    break
                started = perf_counter()
                record = await model.run(dependency_workflow, {"case": case, "arm": arm})
                row = {"case": case, "source_id": CASES_BY_ID[case].source_id,
                       "arm": arm, "repeat": 1, "elapsed_s": round(perf_counter() - started, 3), **record}
                requests = record["requests"]
                usage = [event for event in requests if isinstance(event.get("input"), int)
                         and isinstance(event.get("output"), int)]
                total = sum(event["input"] + event["output"] for event in usage)
                usages_complete = bool(usage) and len(usage) == sum("model" in event for event in requests)
                row["api_tokens"] = total if usages_complete else None
                row["telemetry_complete"] = usages_complete and all("error" not in event for event in requests)
                api_runs += any("model" in event for event in requests)
                infra_errors += bool(requests and all("error" in event for event in requests))
                blocked.update(event["http"] for event in requests if event.get("http") in {401, 402, 403, 404})
                rows[case, arm] = row
                log.write(json.dumps(row, ensure_ascii=False) + "\n")
                log.flush()
                if len(rows) % 20 == 0 or len(rows) == len(jobs) or blocked:
                    print(f"Finished {len(rows)}/{len(jobs)} | with API responses {api_runs} | "
                          f"without any API response after a request error {infra_errors} | HTTP stops {sorted(blocked)}",
                          flush=True)

        print(f"Starting {len(jobs) - len(rows)} workflows, model {model.model}, parallel limit {parallel}", flush=True)
        await asyncio.gather(*(worker() for _ in range(parallel)))

    ordered = [rows[job] for job in jobs if job in rows]
    summary = summarize(ordered)
    for arm, counts in summary.items():
        arm_rows = [row for row in ordered if row["arm"] == arm]
        measured = [row for row in arm_rows if row["telemetry_complete"]]
        counts["measured_runs"] = len(measured)
        counts["median_elapsed_s"] = median(row["elapsed_s"] for row in measured) if measured else None
        counts["median_tokens"] = median(row["api_tokens"] for row in measured) if measured else None
        counts["statuses"] = dict(Counter(row["status"] for row in arm_rows))

    report = {"settings": settings, "summary": summary, "runs": ordered}
    report_path = output / "live-results-200.json"
    temp_path = report_path.with_suffix(".tmp")
    temp_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(temp_path, report_path)
    print(json.dumps(summary, ensure_ascii=False), flush=True)
    if len(ordered) != len(jobs):
        raise SystemExit("Benchmark stopped with incomplete case coverage; see the saved journal")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--parallel", type=int, default=24)
    arguments = parser.parse_args()
    if arguments.parallel < 1:
        parser.error("--parallel must be positive")
    asyncio.run(measure(arguments.project, arguments.output, arguments.parallel))
