"""Grade the submitted CLI with fresh input and a separate verifier."""
import json
import os
import signal
import subprocess
import sys
import tempfile
from pathlib import Path


def job(name, attempts, maximum, now, deadline):
    return dict(id=name, attempts=attempts, max_attempts=maximum, now=now, deadline=deadline)


CASES = (
    ([], []),
    ([job("before", 1, 2, 10, 12)], [{"id": "before", "retry_at": 11}]),
    ([job("exact", 3, 5, 6, 10), job("late", 3, 5, 7, 10)],
     [{"id": "exact", "retry_at": 10}]),
    ([job("spent", 2, 2, 1, 100), job("overspent", 3, 2, 1, 100)], []),
    ([job("capped", 35, 40, 100, 160), job("under-cap", 6, 9, 100, 132)],
     [{"id": "under-cap", "retry_at": 132}, {"id": "capped", "retry_at": 160}]),
    ([job("zz", 1, 3, 12, 100), job("aa", 2, 3, 11, 100), job("bb", 1, 3, 2, 100)],
     [{"id": "bb", "retry_at": 3}, {"id": "aa", "retry_at": 13}, {"id": "zz", "retry_at": 13}]),
)


def evaluate(candidate, isolate=True):
    script = Path(candidate).absolute()
    report = {"passed": 0, "total": len(CASES)}
    if script.is_symlink() or not script.is_file():
        return report
    identity = {"user": 65534, "group": 65534, "extra_groups": []} if isolate else {}
    with tempfile.TemporaryDirectory() as workdir:
        os.chmod(workdir, 0o755)
        for jobs, expected in CASES:
            with subprocess.Popen(
                [sys.executable, "-I", "-S", str(script)],
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                cwd=workdir, env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"},
                start_new_session=True, **identity,
            ) as process:
                try:
                    output, _ = process.communicate(json.dumps(jobs).encode(), timeout=2)
                    actual = json.loads(output)
                    if process.returncode == 0 and json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True):
                        report["passed"] += 1
                except (subprocess.TimeoutExpired, ValueError):
                    pass
                finally:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
    return report


if __name__ == "__main__":
    report = evaluate("/workspace/retry.py")
    log = Path("/logs/verifier")
    (log / "checks.json").write_text(json.dumps(report) + "\n")
    (log / "reward.txt").write_text("1" if report["passed"] == report["total"] else "0")
