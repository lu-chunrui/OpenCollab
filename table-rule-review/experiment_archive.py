"""Store experiment plans, per-run artifacts and a shared JSONL index."""

from contextlib import contextmanager
from datetime import datetime, timezone
from difflib import unified_diff
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import time
from uuid import uuid4

from filelock import FileLock


def timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def redact(text, secret):
    return text.replace(secret, "[redacted]") if secret else text


def json_file(path, value, *, secret=""):
    text = redact(json.dumps(value, ensure_ascii=False, indent=2, default=str), secret)
    path.write_text(text + "\n", encoding="utf-8")


def git_output(workspace, *args):
    return subprocess.check_output(["git", "-C", str(workspace), "-c", "core.fsmonitor=false", *args],
                                   stderr=subprocess.PIPE, timeout=30)


class Batch:
    def __init__(self, entry, jobs, settings):
        root = Path(os.getenv("LU_EXPERIMENT_ROOT") or Path(__file__).resolve().parents[1]).resolve()
        self.root = root
        self.batch_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ") + "-" + uuid4().hex[:12]
        self.results = root / "results"
        self.raw = self.results / "raw"
        self.evidence = self.results / "evidence" / self.batch_id
        plans = root / "plans"
        for directory in (plans, self.raw, self.evidence):
            directory.mkdir(parents=True, exist_ok=True)
        self.entry = entry
        self.settings = settings
        json_file(plans / f"{self.batch_id}.json", {
            "schema_version": 1, "batch_id": self.batch_id, "entry": entry,
            "created_at": timestamp(), "settings": settings,
            "runs": [dict(case=case, method=method, repeat=repeat) for case, method, repeat in jobs],
        })
        print(f"Experiment archive: {self.batch_id} ({root})", flush=True)

    def exclude(self, case, method, repeat, reason, **details):
        json_file(self.evidence / f"excluded-{uuid4().hex}.json",
                  dict(case=case, method=method, repeat=repeat, reason=reason, **details))

    def diagnostic(self, name, details):
        json_file(self.evidence / f"{name}.json", details)

    @contextmanager
    def attempt(self, case, method, repeat=1, *, secret=""):
        attempt = Attempt(self, case, method, repeat, secret)
        try:
            yield attempt
        except BaseException as exc:
            attempt.record.update(status="interrupted" if not isinstance(exc, Exception) else "error",
                                  reason=str(exc) or type(exc).__name__, error_type=type(exc).__name__)
            raise
        finally:
            attempt.save()


class Attempt:
    def __init__(self, batch, case, method, repeat, secret):
        self.batch = batch
        self.secret = secret
        self.run_id = f"{batch.batch_id}-{uuid4().hex[:16]}"
        self.raw = batch.raw / self.run_id
        self.raw.mkdir()
        self.started = time.monotonic()
        self.base = None
        self.record = dict(case=case, method=method, repeat=repeat, started_at=timestamp())
        self.audit = dict(scope="unavailable", changed_paths=None,
                          outside_allowed_paths=None, runtime_access=None)

    def complete(self, record, *, passed=None):
        self.record.update(record)
        if "passed" not in record:
            self.record["passed"] = passed

    def collect_logs(self, directory, *names):
        for name in names:
            source = directory / name
            if source.is_file():
                shutil.copyfile(source, self.raw / name)

    @contextmanager
    def git_workspace(self, workspace, trace, *, allowed=None):
        try:
            yield
        finally:
            # Save partial evidence even if the worker or evaluator raises.
            try:
                entries = (("workspace.tar", workspace), ("trace.tar", trace))
                for name, directory in entries:
                    if directory.is_dir():
                        with tarfile.open(self.raw / name, "w") as archive:
                            archive.add(directory, arcname=directory.name,
                                        filter=lambda info: None if ".git" in Path(info.name).parts else info)
                if self.base:
                    patch = git_output(workspace, "diff", "--no-ext-diff", "--no-textconv", "--binary", self.base, "--")
                    (self.raw / "changes.diff").write_bytes(patch)
                    tracked = git_output(workspace, "diff", "--no-ext-diff", "--name-only",
                                         "--no-renames", "-z", self.base, "--")
                    untracked = git_output(workspace, "ls-files", "--others", "--exclude-standard", "-z")
                    paths = sorted(set((tracked + untracked).decode(errors="replace").split("\0")) - {""})
                    self.audit = dict(scope="final_git_workspace", changed_paths=paths,
                                      outside_allowed_paths=sorted(set(paths) - allowed) if allowed is not None else None,
                                      runtime_access=None)
            except (OSError, subprocess.SubprocessError, tarfile.TarError) as exc:
                self.record["archive_error"] = f"{type(exc).__name__}: {exc}"

    def structured_workspace(self, before, after, *, allowed=None):
        if not after:
            return
        workspace, diff, paths = self.raw / "workspace", [], []
        workspace.mkdir()
        for name, source in after.items():
            if isinstance(name, str) and Path(name).name == name and name not in {"", ".", ".."}:
                (workspace / name).write_text(source, encoding="utf-8")
        if before is None:
            return
        for name in sorted(set(before) | set(after)):
            if before.get(name) != after.get(name):
                paths.append(name)
                diff.extend(unified_diff(before.get(name, "").splitlines(keepends=True),
                                         after.get(name, "").splitlines(keepends=True),
                                         fromfile=f"a/{name}" if name in before else "/dev/null",
                                         tofile=f"b/{name}" if name in after else "/dev/null"))
        (self.raw / "changes.diff").write_text("".join(diff), encoding="utf-8")
        self.audit = dict(scope="structured_sources", changed_paths=paths,
                          outside_allowed_paths=sorted(set(paths) - allowed) if allowed is not None else None,
                          runtime_access=None)

    def save(self):
        record = self.record
        status = record.get("status", "error")
        passed = record.get("passed")
        row = dict(
            schema_version=1, batch_id=self.batch.batch_id, run_id=self.run_id, entry=self.batch.entry,
            case=record["case"], method=record["method"], repeat=record["repeat"],
            started_at=record["started_at"], finished_at=timestamp(), status=status,
            reason=record.get("reason"), tokens=record.get("tokens"),
            api_tokens=record.get("api_tokens", record.get("total_tokens")),
            elapsed_s=record.get("elapsed_s"),
            wall_elapsed_s=round(time.monotonic() - self.started, 3),
            passed=passed, score=int(passed) if isinstance(passed, bool) else None,
            audit=self.audit, raw_dir=str(self.raw.relative_to(self.batch.root).as_posix()),
        )
        json_file(self.raw / "record.json", {**record, **row}, secret=self.secret)
        if status not in {"completed", "complete", "done", "success"} or passed is False or \
                self.audit["outside_allowed_paths"] or record.get("archive_error"):
            json_file(self.batch.evidence / f"{self.run_id}.json",
                      {**row, "archive_error": record.get("archive_error"),
                       "artifacts": [path.name for path in sorted(self.raw.iterdir())]},
                      secret=self.secret)
            patch = self.raw / "changes.diff"
            if patch.is_file() and patch.stat().st_size:
                shutil.copyfile(patch, self.batch.evidence / f"{self.run_id}.diff")
        line = redact(json.dumps(row, ensure_ascii=False, default=str), self.secret)
        journal = self.batch.results / "runs.jsonl"
        with FileLock(str(journal) + ".lock"), journal.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")
