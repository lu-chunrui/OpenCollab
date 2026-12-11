"""Neutral checkpoint used by the three native comparison workflows."""

import json
from pathlib import Path
import subprocess
import sys
import time


def main():
    root = Path(subprocess.check_output(["git", "rev-parse", "--show-toplevel"], text=True).strip())
    mailbox = root / ".live-dependency"
    mailbox.mkdir(exist_ok=True)
    reply = mailbox / "reply.json"
    request = mailbox / "request.json"
    if not request.exists():
        args = sys.argv[1:]
        role = None
        if len(args) >= 2 and args[0] == "--role":
            role, args = args[1], args[2:]
        pending = request.with_suffix(".tmp")
        pending.write_text(json.dumps({"functions": args, "role": role}), encoding="utf-8")
        pending.replace(request)
    deadline = time.monotonic() + 20
    while not reply.is_file():
        if time.monotonic() >= deadline:
            raise SystemExit("Upstream checkpoint did not answer")
        time.sleep(0.04)
    print(reply.read_text(encoding="utf-8"))


if __name__ == "__main__":
    main()
