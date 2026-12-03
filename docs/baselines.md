# External baseline Elo catalog

Keel Arena measures Keel-specific Edge Gauntlet performance. Before you spend a
local run, the **baseline catalog** estimates how a model already stands on
public coding/agent benchmarks such as Terminal-Bench, DeepSWE, and ClawBench.

```text
Hugging Face models + size tiers
        │
        ▼
External scores (TB / DeepSWE / ClawBench / …)
        │
        ▼
Size-aware + overall Elo   ←── pre-screen / expectancies
        │
        ▼
Keel Arena Edge Gauntlet   ←── Keel-specific measurement add-on
```

## Catalog contract

Executable validator: `keel_arena/baselines.py`. Demo fixture:
`examples/baselines/catalog.json`.

| Field | Meaning |
| --- | --- |
| `purpose` | `demonstration` (synthetic/tooling demo) or `published_snapshot` (attributed public leaderboard import) |
| `sources` | Benchmark ids with Hub dataset / metric / license notes |
| `models` | Stable ids, optional `huggingface_id`, `param_count_b`, derived `size_tier`, aliases |
| `scores` | Normalized `metric_value` in `[0, 1]` plus harness and provenance |

Size tiers: `lt-3B`, `3-8B`, `8-32B`, `32-70B`, `70B-plus`, and `frontier` when
parameter count is unknown (typical API models).

Elo is deterministic: within a board, every model pair is a win/loss/tie from
their scores, then the same ordered Elo update used by Arena pairwise judging
(`compute_elo`). Overall Elo uses each model's mean of per-source best scores.
Never treat baseline Elo as an Arena grade.

## CLI

```sh
# Model list (optionally filter by size tier or source coverage)
python3 -m keel_arena list-models \
  --baselines examples/baselines/catalog.json \
  --size-tier 3-8B

# Full baseline board (overall + by source + by size)
python3 -m keel_arena baselines \
  --baselines examples/baselines/catalog.json \
  --format markdown

# Expectancy for one Hugging Face id or contestant alias before an Arena run
python3 -m keel_arena predict \
  --baselines examples/baselines/catalog.json \
  --model Qwen/Qwen2.5-Coder-7B-Instruct \
  --format markdown

# Annotate an Arena report with matched baseline Elo
python3 -m keel_arena report examples/synthetic-gauntlet-results.json \
  --baselines examples/baselines/catalog.json \
  --format markdown

# Opt-in Hub refresh for ClawBench (network; never used by CI)
python3 -m keel_arena fetch-baselines --source clawbench --out "$PRIVATE_DIR/clawbench.json"
```

`init-study --baselines …` attaches a `baseline_preview` map so contestant names
that alias into the catalog show expected Elo/size-tier rank before Harbor work.

## Provenance rules

- Ship only deliberate public fixtures under `examples/baselines/`.
- Label synthetic rankings `purpose: "demonstration"` and
  `provenance: "synthetic_demonstration"`.
- Imported public CSVs use `purpose: "published_snapshot"` and keep Hub license
  notes. Review before committing.
- Private full leaderboards, trajectories, and endpoints stay outside Git.
- CI never fetches Hub snapshots or calls models.

## Relationship to Arena Elo

| Signal | Source | Use |
| --- | --- | --- |
| Baseline Elo | External TB / DeepSWE / ClawBench-style scores | Pre-screen models by size before spending local compute |
| Pairwise Arena Elo | Blinded Frontier LLM judge on Arena tasks | Keel-specific relative preference after a study |
| Task-mean / grade | Protected Arena verifiers | Primary Keel Edge Gauntlet outcome |
