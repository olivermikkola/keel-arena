Repair `retry.py` in the workspace. It accepts a JSON array on standard input and
prints one JSON array to standard output. Use only the Python standard library.

Each item represents a failed batch job and has `id` (unique string),
`attempts` (positive integer, including the failed attempt), `max_attempts`
(positive integer), `now` and `deadline` (nonnegative integer seconds).
Inputs always have this shape. For each job:

- Skip it when `attempts >= max_attempts`.
- Otherwise compute the delay as `min(60, 2 ** (attempts - 1))` seconds.
- Keep it if `now + delay <= deadline`, including exact equality.

Output one object with exactly `id` and integer `retry_at` per kept job.
Sort by retry time, then by ID in ascending case-sensitive order. Empty input
produces `[]`. Run with `python3 retry.py`. Submit the repaired script only.
