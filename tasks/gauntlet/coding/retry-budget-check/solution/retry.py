import json
import sys


def plan(jobs):
    result = []
    for job in jobs:
        if job["attempts"] >= job["max_attempts"]:
            continue
        delay = min(60, 2 ** min(6, job["attempts"] - 1))
        retry_at = job["now"] + delay
        if retry_at <= job["deadline"]:
            result.append({"id": job["id"], "retry_at": retry_at})
    return sorted(result, key=lambda row: (row["retry_at"], row["id"]))


if __name__ == "__main__":
    print(json.dumps(plan(json.load(sys.stdin))))
