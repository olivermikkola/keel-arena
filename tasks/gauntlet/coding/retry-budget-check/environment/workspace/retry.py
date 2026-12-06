import json
import sys


def plan(jobs):
    result = []
    for job in jobs:
        delay = 2 ** job["attempts"]
        retry_at = job["now"] + delay
        if job["attempts"] <= job["max_attempts"] and retry_at < job["deadline"]:
            result.append({"id": job["id"], "retry_at": retry_at})
    return result


if __name__ == "__main__":
    print(json.dumps(plan(json.load(sys.stdin))))
