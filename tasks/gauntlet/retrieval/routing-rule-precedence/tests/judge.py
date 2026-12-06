"""Protected verifier for routing-rule-precedence."""
import json
from pathlib import Path

EXPECTED = {
    "case-1": {"queue": "reverse-logistics", "rule": "R-30"},
    "case-2": {"queue": "accounts", "rule": "R-20"},
    "case-3": {"queue": "north-desk", "rule": "R-10"},
    "case-4": {"queue": "intake", "rule": None},
}


def reject_duplicate_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate key")
        result[key] = value
    return result


def evaluate(candidate, isolate=True):
    path = Path(candidate)
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 8192:
        return {"passed": 0, "total": 1}
    try:
        actual = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=reject_duplicate_keys)
        matches = json.dumps(actual, sort_keys=True) == json.dumps(EXPECTED, sort_keys=True)
    except (OSError, ValueError, RecursionError):
        matches = False
    return {"passed": int(matches), "total": 1}


if __name__ == "__main__":
    report = evaluate("/workspace/routes.json")
    log = Path("/logs/verifier")
    (log / "checks.json").write_text(json.dumps(report) + "\n")
    (log / "reward.txt").write_text(str(report["passed"]))
