import asyncio
import subprocess

from main_experiment import official_worker


def test_verified_delivery_rejects_missing_boundary_fix_and_stale_pass(tmp_path, monkeypatch):
    class LocalChecks:
        def __init__(self, workspace):
            self.workspace = workspace

        async def exec_cmd(self, command, timeout):
            return subprocess.run(["/bin/sh", "-c", command], cwd=self.workspace, capture_output=True,
                                  text=True, timeout=timeout, check=False)

        async def cleanup(self):
            pass

    monkeypatch.setattr(official_worker, "CandidateEnvironment", LocalChecks)

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path).decode().strip()

    git("init", "-q")
    git("config", "user.email", "test@example.invalid")
    git("config", "user.name", "Test")
    for name, source in {
        "a.py": "def read_value(x):\n    return x + 15 if x == -2 else x + 10\n",
        "b.py": "from a import read_value\n",
        "c.py": "from a import read_value\ndef produce_c(x):\n    return read_value(x)\n",
        "test_public.py": "from c import produce_c\nassert produce_c(0) == 10\n",
    }.items():
        (tmp_path / name).write_text(source, encoding="utf-8")
    git("add", ".")
    git("commit", "-qm", "Old draft")
    old = git("rev-parse", "HEAD")
    (tmp_path / "c.py").write_text(
        "from a import read_value\ndef produce_c(x):\n    return read_value(x) - (5 if x == -2 else 0)\n", encoding="utf-8",
    )
    git("add", "c.py")
    git("commit", "-qm", "Correct the edge case")
    fixed = git("rev-parse", "HEAD")
    git("checkout", "-q", "--detach", old)
    gate = official_worker.VerifiedTeamDelivery(
        tmp_path, {"function": "produce_c", "examples": [([-2], 8), ([0], 10)]},
    )

    async def scenario():
        await gate("coder", "analyst", f"CANDIDATE {old}", "")
        failure = await gate("tester", "analyst", f"PASS {old}", "")
        assert "([-2], 8, 13)" in failure.reply
        assert failure.delivery is None and git("rev-parse", "HEAD") == old

        await gate("coder", "analyst", f"CANDIDATE {fixed}", "")
        await gate("coder", "analyst", f"CANDIDATE {old}", "")
        stale = await gate("tester", "analyst", f"PASS {old}", "")
        assert "latest Coder candidate" in stale.reply and stale.delivery is None
        assert git("rev-parse", "HEAD") == old

        accepted = await gate("tester", "analyst", f"PASS {fixed}", "")
        assert accepted.delivery == f"Delivered verified commit {fixed}."
        assert gate.delivered == fixed and git("rev-parse", "HEAD") == fixed

    asyncio.run(scenario())
