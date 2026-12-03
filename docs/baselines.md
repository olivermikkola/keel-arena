# External baseline Elo catalog

Keel Arena measures Keel-specific Edge Gauntlet performance. Before you spend a
local run, the **baseline catalog** estimates how a model already stands on
public coding/agent/LLM benchmarks — including **Artificial Analysis (AA)
Intelligence Index + component scores**, Terminal-Bench-style AA metrics,
FrontierCode, LiveCodeBench, SciCode, ClawBench, BigCodeBench, and a
size-stratified Open LLM Leaderboard subset.

```text
Hugging Face models + size tiers
        │
        ▼
External scores (AA / TB / DeepSWE-style / ClawBench / BigCodeBench / OLL / …)
        │
        ▼
Size-aware + overall Elo   ←── pre-screen / expectancies
        │
        ▼
Keel Arena Edge Gauntlet   ←── Keel-specific measurement add-on
```

## Shipped snapshots

| Path | Contents |
| --- | --- |
| `examples/baselines/catalog.json` | Default **published** merge: AA Intelligence + AA coding benches + ClawBench + BigCodeBench Instruct |
| `examples/baselines/aa-intelligence.json` | AA Intelligence Index |
| `examples/baselines/aa-coding-benchmarks.json` | AA Terminal-Bench / FrontierCode / LiveCodeBench / SciCode |
| `examples/baselines/aa-capability-benchmarks.json` | AA GPQA / HLE / IFBench / AutomationBench / Tau2 |
| `examples/baselines/clawbench.json` | ClawBench leaderboard CSV |
| `examples/baselines/bigcodebench.json` | BigCodeBench instruct + complete |
| `examples/baselines/open-llm-leaderboard.json` | Size-stratified Open LLM Leaderboard averages |
| `examples/baselines/manifest.json` | Merge all parts |
| `examples/baselines/catalog.demo.json` | Tiny synthetic demonstration fixture for unit tests |

Pass a file, the manifest, or the directory:

```sh
python3 -m keel_arena baselines --baselines examples/baselines/catalog.json --format markdown
python3 -m keel_arena baselines --baselines examples/baselines/manifest.json --format markdown
python3 -m keel_arena baselines --baselines examples/baselines --format markdown
```

Directory/manifest loads merge every part (full multi-source board in memory).
Tracked JSON files stay under the public size limit by design.

## Catalog contract

Executable validator: `keel_arena/baselines.py`.

| Field | Meaning |
| --- | --- |
| `purpose` | `demonstration` or `published_snapshot` |
| `sources` | Benchmark ids with Hub / URL / metric / license notes |
| `models` | Stable ids, optional `huggingface_id`, `param_count_b`, derived `size_tier`, aliases |
| `scores` | Normalized `metric_value` in `[0, 1]` plus harness and provenance |

Size tiers: `lt-3B`, `3-8B`, `8-32B`, `32-70B`, `70B-plus`, and `frontier` when
parameter count is unknown.

Elo is deterministic: within a board, every model pair is a win/loss/tie from
their scores, then the same ordered Elo update used by Arena pairwise judging.
Overall Elo uses each model's mean of per-source best scores. Never treat
baseline Elo as an Arena grade.

## CLI

```sh
# Full published board (default merge)
python3 -m keel_arena list-models --baselines examples/baselines/catalog.json --size-tier 3-8B
python3 -m keel_arena baselines --baselines examples/baselines --format markdown
python3 -m keel_arena predict --baselines examples/baselines \
  --model Qwen/Qwen2.5-Coder-7B-Instruct --format markdown

# Annotate Arena results with matched baseline Elo
python3 -m keel_arena report examples/synthetic-gauntlet-results.json \
  --baselines examples/baselines/catalog.json --format markdown

# Opt-in live refresh (network; never CI). Parquet sources need optional pyarrow.
python3 -m keel_arena fetch-baselines --source aa-embed --out "$PRIVATE_DIR/aa.json"
python3 -m keel_arena fetch-baselines --source clawbench --out "$PRIVATE_DIR/claw.json"
python3 -m keel_arena fetch-baselines --source bigcodebench --out "$PRIVATE_DIR/bcb.json"
python3 -m keel_arena fetch-baselines --source open-llm-leaderboard --out "$PRIVATE_DIR/oll.json"
python3 -m keel_arena fetch-baselines --source all --out "$PRIVATE_DIR/baselines-all.json"
```

`aa-embed` scrapes the public Artificial Analysis embed page (Intelligence Index
plus component scores). It does **not** require an AA API key. A paid/pro AA API
key is optional for other workflows and is never used by CI.

## Provenance rules

- Ship only deliberate public fixtures under `examples/baselines/`.
- Label synthetic rankings `purpose: "demonstration"`.
- Published snapshots keep Hub / AA attribution notes. Review before committing.
- Private full leaderboards, trajectories, and endpoints stay outside Git.
- CI never fetches Hub/AA snapshots or calls models.

## Relationship to Arena Elo

| Signal | Source | Use |
| --- | --- | --- |
| Baseline Elo | External AA / ClawBench / BigCodeBench / OLL / … | Pre-screen models by size before spending local compute |
| Pairwise Arena Elo | Blinded Frontier LLM judge on Arena tasks | Keel-specific relative preference after a study |
| Task-mean / grade | Protected Arena verifiers | Primary Keel Edge Gauntlet outcome |
