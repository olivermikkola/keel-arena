"""External benchmark baselines, model catalog, and size-aware Elo.

Keel Arena remains the Keel-specific measurement layer. This module holds the
shared pre-Arena catalog: Hugging Face model identity, size tiers, and
normalized scores from public sources such as Terminal-Bench, DeepSWE, and
ClawBench. All core paths are offline; Hub refresh is opt-in and never runs in
CI.
"""

from __future__ import annotations

import csv
import io
import json
import math
import re
import urllib.error
import urllib.request
from pathlib import Path

from .results import InvalidResult, compute_elo, finite, identifier, require

SCHEMA_VERSION = 1
PURPOSES = ("demonstration", "published_snapshot")
SIZE_TIERS = (
    ("lt-3B", 0.0, 3.0),
    ("3-8B", 3.0, 8.0),
    ("8-32B", 8.0, 32.0),
    ("32-70B", 32.0, 70.0),
    ("70B-plus", 70.0, math.inf),
)
FRONTIER_TIER = "frontier"
DEFAULT_K = 32.0
DEFAULT_INITIAL = 1500.0
MAX_SOURCES = 128
MAX_MODELS = 4096
MAX_SCORES = 50000
AA_CODING_METRICS = {
    "terminalbench-4-1": "aa-terminalbench-4-1",
    "terminalbench-2-1": "aa-terminalbench-2-1",
    "frontiercode-2-0": "aa-frontiercode-2-0",
    "livecodebench": "aa-livecodebench",
    "scicode": "aa-scicode",
}
AA_CAPABILITY_METRICS = {
    "gpqa-diamond": "aa-gpqa-diamond",
    "hle-diamond": "aa-hle-diamond",
    "ifbench": "aa-ifbench",
    "automationbench-aa": "aa-automationbench",
    "tau2-bench": "aa-tau2-bench",
}
HUB_SNAPSHOTS = {
    "clawbench": {
        "url": (
            "https://huggingface.co/datasets/NAIL-Group/ClawBench/"
            "resolve/main/leaderboard/results.csv"
        ),
        "source_id": "clawbench",
        "display_name": "ClawBench",
        "hub_dataset": "NAIL-Group/ClawBench",
        "metric": "pass_rate",
        "license_note": "Apache-2.0 leaderboard CSV from NAIL-Group/ClawBench",
    },
    "aa-embed": {
        "url": "https://artificialanalysis.ai/embed/llm-leaderboard",
        "source_id": "aa-intelligence",
        "display_name": "Artificial Analysis",
        "metric": "intelligence_index_and_components",
        "license_note": "Public AA embed HTML snapshot (not an official bulk API dump)",
    },
    "bigcodebench": {
        "url": (
            "https://huggingface.co/datasets/bigcode/bigcodebench-results/"
            "resolve/main/data/train-00000-of-00001.parquet"
        ),
        "source_id": "bigcodebench-instruct",
        "display_name": "BigCodeBench",
        "hub_dataset": "bigcode/bigcodebench-results",
        "metric": "instruct_and_complete",
        "license_note": "BigCodeBench public results parquet",
    },
    "open-llm-leaderboard": {
        "url": (
            "https://huggingface.co/datasets/open-llm-leaderboard/contents/"
            "resolve/main/data/train-00000-of-00001.parquet"
        ),
        "source_id": "open-llm-leaderboard",
        "display_name": "Open LLM Leaderboard",
        "hub_dataset": "open-llm-leaderboard/contents",
        "metric": "average",
        "license_note": "Open LLM Leaderboard contents parquet",
    },
}


def _object(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, "duplicate JSON object key")
        result[key] = value
    return result


def size_tier_for(param_count_b):
    """Map a parameter count in billions to a coarse size tier."""
    if param_count_b is None:
        return FRONTIER_TIER
    require(finite(param_count_b, 0), "invalid param_count_b")
    for name, lo, hi in SIZE_TIERS:
        if lo <= float(param_count_b) < hi:
            return name
    return "70B-plus"


def _normalize_key(value):
    return re.sub(r"[^a-z0-9]+", "-", str(value).strip().lower()).strip("-")


def _model_id_ok(value):
    return isinstance(value, str) and bool(
        re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._/-]{0,190}", value)
    )


def _read_json_object(path):
    with Path(path).open("rb") as source:
        raw = source.read(16 * 1024 * 1024 + 1)
    require(len(raw) <= 16 * 1024 * 1024, "input exceeds 16 MiB")
    return json.loads(raw, object_pairs_hook=_object)


def load_catalog(path):
    """Load one catalog JSON, a manifest of parts, or a baselines directory."""
    target = Path(path)
    if target.is_dir():
        manifest = target / "manifest.json"
        if manifest.is_file():
            return load_catalog(manifest)
        parts = sorted(
            p for p in target.glob("*.json")
            if p.name not in {"manifest.json"} and not p.name.endswith(".demo.json")
            and p.name != "catalog.json"
        )
        require(parts, "baselines directory has no catalog parts")
        merged = None
        for part in parts:
            catalog = load_catalog(part)
            merged = catalog if merged is None else merge_catalogs(merged, catalog)
        return merged
    data = _read_json_object(target)
    if target.name == "manifest.json" or (
        isinstance(data, dict) and isinstance(data.get("parts"), list) and "models" not in data
    ):
        require(isinstance(data.get("parts"), list) and data["parts"], "manifest parts required")
        require(len(data["parts"]) <= 64, "too many manifest parts")
        merged = None
        for part in data["parts"]:
            require(isinstance(part, str) and part.endswith(".json"), "invalid manifest part")
            catalog = load_catalog(target.parent / part)
            merged = catalog if merged is None else merge_catalogs(merged, catalog)
        require(merged is not None, "manifest produced no catalog")
        return merged
    validate_catalog(data)
    return data


def validate_catalog(data):
    require(isinstance(data, dict), "catalog must be an object")
    require(
        set(data).issubset({
            "schema_version", "purpose", "generated_at", "notes",
            "sources", "models", "scores",
        }),
        "unexpected catalog field",
    )
    require(data.get("schema_version") == SCHEMA_VERSION, "unsupported baseline schema")
    require(data.get("purpose") in PURPOSES, "invalid baseline purpose")
    require(isinstance(data.get("generated_at"), str) and 1 <= len(data["generated_at"]) <= 64,
            "invalid generated_at")
    if "notes" in data:
        require(isinstance(data["notes"], str) and len(data["notes"]) <= 8000, "invalid notes")

    sources = data.get("sources")
    require(isinstance(sources, dict) and sources, "sources required")
    require(len(sources) <= MAX_SOURCES, "too many sources")
    for source_id, source in sources.items():
        require(identifier(source_id), "invalid source id")
        require(isinstance(source, dict), "source must be an object")
        require(
            set(source).issubset({
                "display_name", "hub_dataset", "metric", "url", "snapshot_date",
                "license_note", "task_count",
            }),
            f"unexpected field in source {source_id}",
        )
        for key in ("display_name", "metric"):
            require(isinstance(source.get(key), str) and 1 <= len(source[key]) <= 160,
                    f"invalid source.{key}")
        for key in ("hub_dataset", "url", "snapshot_date", "license_note"):
            if key in source:
                require(isinstance(source[key], str) and len(source[key]) <= 400,
                        f"invalid source.{key}")
        if "task_count" in source:
            require(type(source["task_count"]) is int and 1 <= source["task_count"] <= 100000,
                    "invalid source.task_count")

    models = data.get("models")
    require(isinstance(models, dict) and models, "models required")
    require(len(models) <= MAX_MODELS, "too many models")
    for model_id, model in models.items():
        require(identifier(model_id), "invalid model id")
        require(isinstance(model, dict), "model must be an object")
        require(
            set(model).issubset({
                "display_name", "huggingface_id", "param_count_b", "size_tier",
                "aliases", "family", "notes",
            }),
            f"unexpected field in model {model_id}",
        )
        require(isinstance(model.get("display_name"), str) and 1 <= len(model["display_name"]) <= 200,
                "invalid model.display_name")
        if "huggingface_id" in model and model["huggingface_id"] is not None:
            require(_model_id_ok(model["huggingface_id"]), "invalid huggingface_id")
        if "param_count_b" in model and model["param_count_b"] is not None:
            require(finite(model["param_count_b"], 0) and model["param_count_b"] <= 1e6,
                    "invalid param_count_b")
        expected_tier = size_tier_for(model.get("param_count_b"))
        require(model.get("size_tier") == expected_tier, "size_tier must match param_count_b")
        if "aliases" in model:
            require(isinstance(model["aliases"], list) and len(model["aliases"]) <= 64,
                    "invalid aliases")
            for alias in model["aliases"]:
                require(isinstance(alias, str) and 1 <= len(alias) <= 200, "invalid alias")
        if "family" in model:
            require(isinstance(model["family"], str) and len(model["family"]) <= 80, "invalid family")
        if "notes" in model:
            require(isinstance(model["notes"], str) and len(model["notes"]) <= 400, "invalid notes")

    scores = data.get("scores")
    require(isinstance(scores, list) and scores, "scores required")
    require(len(scores) <= MAX_SCORES, "too many scores")
    seen = set()
    for index, row in enumerate(scores):
        require(isinstance(row, dict), f"score[{index}] must be an object")
        require(
            set(row).issubset({
                "model", "source", "harness", "metric_value", "metric_raw",
                "n_tasks", "provenance", "notes",
            }),
            f"unexpected field in score[{index}]",
        )
        require(row.get("model") in models, f"score[{index}] unknown model")
        require(row.get("source") in sources, f"score[{index}] unknown source")
        require(isinstance(row.get("harness"), str) and identifier(row["harness"]),
                "invalid harness")
        require(finite(row.get("metric_value"), 0) and row["metric_value"] <= 1.0,
                "metric_value must be in [0, 1]")
        if "metric_raw" in row:
            require(isinstance(row["metric_raw"], str) and len(row["metric_raw"]) <= 80,
                    "invalid metric_raw")
        if "n_tasks" in row and row["n_tasks"] is not None:
            require(type(row["n_tasks"]) is int and 1 <= row["n_tasks"] <= 100000, "invalid n_tasks")
        require(isinstance(row.get("provenance"), str) and 1 <= len(row["provenance"]) <= 80,
                "invalid provenance")
        if "notes" in row:
            require(isinstance(row["notes"], str) and len(row["notes"]) <= 400, "invalid notes")
        key = (row["model"], row["source"], row["harness"])
        require(key not in seen, "duplicate model/source/harness score")
        seen.add(key)
    return data


def index_models(catalog):
    """Map normalized aliases and HF ids to catalog model ids."""
    lookup = {}
    for model_id, model in catalog["models"].items():
        keys = [model_id, model["display_name"]]
        if model.get("huggingface_id"):
            keys.append(model["huggingface_id"])
            keys.append(model["huggingface_id"].split("/")[-1])
        keys.extend(model.get("aliases") or [])
        for key in keys:
            lookup[_normalize_key(key)] = model_id
    return lookup


def resolve_model(catalog, query):
    """Resolve a user/contestant string to a catalog model id, or None."""
    if not isinstance(query, str) or not query.strip():
        return None
    lookup = index_models(catalog)
    direct = lookup.get(_normalize_key(query))
    if direct:
        return direct
    # Contestant specs may look like openai/qwen4-4b@http://...
    head = query.split("@", 1)[0].split("=", 1)[-1].strip()
    return lookup.get(_normalize_key(head))


def _pairwise_from_scores(rows, k_factor=DEFAULT_K, initial=DEFAULT_INITIAL):
    """Build deterministic Elo from ordered score rows on one common metric."""
    if len(rows) < 2:
        names = sorted({row["model"] for row in rows})
        return {
            name: {
                "elo": float(initial),
                "wins": 0,
                "losses": 0,
                "ties": 0,
                "consistent": 0,
                "total": 0,
                "position_consistency": None,
            }
            for name in names
        }
    contestants = sorted({row["model"] for row in rows})
    by_model = {row["model"]: row["metric_value"] for row in rows}
    pairwise = []
    for left, right in (
        (a, b) for i, a in enumerate(contestants) for b in contestants[i + 1:]
    ):
        left_score = by_model[left]
        right_score = by_model[right]
        if abs(left_score - right_score) < 1e-12:
            winner = "tie"
        elif left_score > right_score:
            winner = "left"
        else:
            winner = "right"
        pairwise.append({
            "task": "baseline",
            "repetition": 0,
            "left": left,
            "right": right,
            "winner": winner,
            "position_consistent": True,
        })
    return compute_elo(contestants, pairwise, k_factor=k_factor, initial=initial)


def _best_score_rows(catalog, source_id=None, size_tier=None):
    """One row per model: highest metric_value for the selected source filter."""
    best = {}
    for row in catalog["scores"]:
        if source_id is not None and row["source"] != source_id:
            continue
        model = catalog["models"][row["model"]]
        if size_tier is not None and model["size_tier"] != size_tier:
            continue
        current = best.get(row["model"])
        if current is None or row["metric_value"] > current["metric_value"]:
            best[row["model"]] = row
    return list(best.values())


def compute_baseline_elo(catalog, source_id=None, size_tier=None,
                         k_factor=DEFAULT_K, initial=DEFAULT_INITIAL):
    """Elo from baseline scores, optionally restricted to one source or size tier."""
    validate_catalog(catalog)
    if source_id is not None:
        require(source_id in catalog["sources"], "unknown source")
    if size_tier is not None:
        allowed = {name for name, _, _ in SIZE_TIERS} | {FRONTIER_TIER}
        require(size_tier in allowed, "unknown size tier")
    rows = _best_score_rows(catalog, source_id=source_id, size_tier=size_tier)
    ratings = _pairwise_from_scores(rows, k_factor=k_factor, initial=initial)
    enriched = {}
    for model_id, rating in ratings.items():
        model = catalog["models"][model_id]
        score = next(row for row in rows if row["model"] == model_id)
        enriched[model_id] = {
            **rating,
            "display_name": model["display_name"],
            "huggingface_id": model.get("huggingface_id"),
            "param_count_b": model.get("param_count_b"),
            "size_tier": model["size_tier"],
            "metric_value": score["metric_value"],
            "source": score["source"],
            "harness": score["harness"],
            "provenance": score["provenance"],
        }
    return enriched


def summarize_catalog(catalog):
    """Full baseline board: overall Elo, per-source Elo, and per-size-tier Elo."""
    validate_catalog(catalog)
    overall_rows = _best_score_rows(catalog)
    # Composite metric: mean of each model's best score per source.
    composite = {}
    for row in catalog["scores"]:
        composite.setdefault(row["model"], []).append(row["metric_value"])
    composite_rows = [
        {
            "model": model_id,
            "metric_value": sum(values) / len(values),
            "source": "composite",
            "harness": "mean-best-per-source",
            "provenance": "derived",
        }
        for model_id, values in composite.items()
    ]
    overall = _pairwise_from_scores(composite_rows)
    by_source = {
        source_id: compute_baseline_elo(catalog, source_id=source_id)
        for source_id in sorted(catalog["sources"])
    }
    tiers_present = sorted({model["size_tier"] for model in catalog["models"].values()})
    by_size = {
        tier: compute_baseline_elo(catalog, size_tier=tier)
        for tier in tiers_present
        if len(_best_score_rows(catalog, size_tier=tier)) >= 1
    }
    models = {}
    for model_id, model in catalog["models"].items():
        source_scores = {
            row["source"]: {
                "metric_value": row["metric_value"],
                "harness": row["harness"],
                "provenance": row["provenance"],
                "metric_raw": row.get("metric_raw"),
            }
            for row in catalog["scores"]
            if row["model"] == model_id
        }
        models[model_id] = {
            **model,
            "scores": source_scores,
            "composite_metric": (
                sum(v["metric_value"] for v in source_scores.values()) / len(source_scores)
                if source_scores else None
            ),
            "elo": overall.get(model_id, {}).get("elo"),
        }
    ranked = sorted(
        models.items(),
        key=lambda item: (
            -(item[1]["elo"] if item[1]["elo"] is not None else -1e9),
            item[0],
        ),
    )
    return {
        "schema_version": SCHEMA_VERSION,
        "purpose": catalog["purpose"],
        "generated_at": catalog["generated_at"],
        "notes": catalog.get("notes"),
        "sources": catalog["sources"],
        "model_count": len(models),
        "score_count": len(catalog["scores"]),
        "models": {model_id: models[model_id] for model_id, _ in ranked},
        "elo_overall": {
            model_id: {
                **overall[model_id],
                "display_name": models[model_id]["display_name"],
                "size_tier": models[model_id]["size_tier"],
                "huggingface_id": models[model_id].get("huggingface_id"),
                "composite_metric": models[model_id]["composite_metric"],
            }
            for model_id in sorted(overall, key=lambda n: (-overall[n]["elo"], n))
        },
        "elo_by_source": by_source,
        "elo_by_size_tier": by_size,
        "covered_best_scores": len(overall_rows),
    }


def predict_model(catalog, query):
    """Estimate expected standing for a model before a Keel Arena run."""
    summary = summarize_catalog(catalog)
    model_id = resolve_model(catalog, query)
    require(model_id is not None, "model not found in baseline catalog")
    model = summary["models"][model_id]
    tier = model["size_tier"]
    tier_board = summary["elo_by_size_tier"].get(tier) or {}
    peers = [
        {
            "model": peer_id,
            "display_name": row["display_name"],
            "elo": row["elo"],
            "metric_value": row["metric_value"],
        }
        for peer_id, row in tier_board.items()
    ]
    peers_sorted = sorted(peers, key=lambda row: (-row["elo"], row["model"]))
    rank = next(
        (index + 1 for index, row in enumerate(peers_sorted) if row["model"] == model_id),
        None,
    )
    overall_rank = next(
        (
            index + 1
            for index, name in enumerate(summary["elo_overall"])
            if name == model_id
        ),
        None,
    )
    return {
        "query": query,
        "model": model_id,
        "display_name": model["display_name"],
        "huggingface_id": model.get("huggingface_id"),
        "param_count_b": model.get("param_count_b"),
        "size_tier": tier,
        "purpose": summary["purpose"],
        "composite_metric": model["composite_metric"],
        "elo": model["elo"],
        "overall_rank": overall_rank,
        "overall_count": len(summary["elo_overall"]),
        "size_tier_rank": rank,
        "size_tier_count": len(peers_sorted),
        "scores": model["scores"],
        "size_tier_peers": peers_sorted,
        "guidance": (
            "Baseline Elo is an external pre-screen from published/demo benchmark "
            "scores. Keel Arena remains the Keel-specific measurement on the Edge "
            "Gauntlet; do not treat baseline Elo as an Arena result."
        ),
    }


def annotate_arena_report(report, catalog):
    """Attach baseline context to an Arena summary for pre/post comparison."""
    summary = summarize_catalog(catalog)
    annotations = {}
    for name, row in report.get("contestants", {}).items():
        model_id = resolve_model(catalog, name)
        if model_id is None:
            annotations[name] = {
                "matched": False,
                "reason": "no baseline catalog match",
            }
            continue
        prediction = predict_model(catalog, model_id)
        annotations[name] = {
            "matched": True,
            "model": prediction["model"],
            "display_name": prediction["display_name"],
            "huggingface_id": prediction["huggingface_id"],
            "size_tier": prediction["size_tier"],
            "baseline_elo": prediction["elo"],
            "baseline_overall_rank": prediction["overall_rank"],
            "baseline_size_tier_rank": prediction["size_tier_rank"],
            "baseline_composite_metric": prediction["composite_metric"],
            "arena_task_mean": row.get("matched_task_mean_solve_rate") or row.get(
                "task_mean_solve_rate"
            ),
            "arena_grade": row.get("grade"),
        }
    return {
        **report,
        "baseline_context": {
            "purpose": summary["purpose"],
            "generated_at": summary["generated_at"],
            "model_count": summary["model_count"],
            "contestants": annotations,
            "guidance": (
                "Baseline context estimates expected external standing before or "
                "beside a Keel Arena run. Arena grades remain the Keel-specific signal."
            ),
        },
    }


def list_models(catalog, size_tier=None, source_id=None):
    summary = summarize_catalog(catalog)
    rows = []
    for model_id, model in summary["models"].items():
        if size_tier is not None and model["size_tier"] != size_tier:
            continue
        if source_id is not None and source_id not in model["scores"]:
            continue
        rows.append({
            "id": model_id,
            "display_name": model["display_name"],
            "huggingface_id": model.get("huggingface_id"),
            "param_count_b": model.get("param_count_b"),
            "size_tier": model["size_tier"],
            "elo": model["elo"],
            "composite_metric": model["composite_metric"],
            "sources": sorted(model["scores"]),
        })
    return {
        "purpose": summary["purpose"],
        "count": len(rows),
        "models": rows,
    }


def markdown_summary(summary):
    lines = [
        "# Keel Arena baseline Elo",
        "",
        f"Purpose: **{summary['purpose']}**",
        "",
        f"Models: {summary['model_count']}; score rows: {summary['score_count']}; "
        f"generated_at: {summary['generated_at']}.",
        "",
        "Arena is the Keel-specific add-on. These ratings are external baselines "
        "(Terminal-Bench / DeepSWE / ClawBench-style sources) used to estimate "
        "standing before a Keel run.",
        "",
        "## Overall Elo",
        "",
        "| Rank | Model | Size tier | Elo | Composite metric | Hugging Face |",
        "| ---: | --- | --- | ---: | ---: | --- |",
    ]
    for rank, (model_id, row) in enumerate(summary["elo_overall"].items(), start=1):
        metric = row.get("composite_metric")
        metric_txt = "unknown" if metric is None else f"{metric:.1%}"
        hf = row.get("huggingface_id") or "—"
        lines.append(
            f"| {rank} | {row['display_name']} (`{model_id}`) | {row['size_tier']} | "
            f"{row['elo']:.1f} | {metric_txt} | {hf} |"
        )

    lines += ["", "## Elo by size tier", ""]
    for tier, board in summary["elo_by_size_tier"].items():
        lines += [f"### {tier}", "",
                  "| Rank | Model | Elo | Best metric | Source |",
                  "| ---: | --- | ---: | ---: | --- |"]
        for rank, (model_id, row) in enumerate(board.items(), start=1):
            lines.append(
                f"| {rank} | {row['display_name']} (`{model_id}`) | {row['elo']:.1f} | "
                f"{row['metric_value']:.1%} | {row['source']} |"
            )
        lines.append("")

    lines += ["## Sources", ""]
    for source_id, source in summary["sources"].items():
        hub = source.get("hub_dataset") or "local"
        lines.append(
            f"- `{source_id}` — {source['display_name']} ({source['metric']}; {hub})"
        )
    if summary.get("notes"):
        lines += ["", "## Notes", "", summary["notes"], ""]
    else:
        lines.append("")
    return "\n".join(lines)


def markdown_prediction(prediction):
    composite = prediction["composite_metric"]
    composite_txt = "unknown" if composite is None else f"{composite:.1%}"
    params = prediction["param_count_b"]
    params_txt = "unknown" if params is None else str(params)
    lines = [
        f"# Baseline prediction: {prediction['display_name']}",
        "",
        f"Query: `{prediction['query']}`",
        f"Catalog model: `{prediction['model']}`",
        f"Purpose: **{prediction['purpose']}**",
        "",
        f"- Size tier: **{prediction['size_tier']}** ({params_txt}B)",
        f"- Overall Elo: **{prediction['elo']:.1f}** "
        f"(rank {prediction['overall_rank']}/{prediction['overall_count']})",
        f"- Size-tier Elo rank: **{prediction['size_tier_rank']}/"
        f"{prediction['size_tier_count']}**",
        f"- Composite metric: {composite_txt}",
        "",
        "## Source scores",
        "",
        "| Source | Metric | Harness | Provenance |",
        "| --- | ---: | --- | --- |",
    ]
    for source_id, row in sorted(prediction["scores"].items()):
        lines.append(
            f"| {source_id} | {row['metric_value']:.1%} | {row['harness']} | "
            f"{row['provenance']} |"
        )
    lines += ["", "## Size-tier peers", "",
              "| Rank | Model | Elo | Metric |",
              "| ---: | --- | ---: | ---: |"]
    for rank, row in enumerate(prediction["size_tier_peers"], start=1):
        marker = " ←" if row["model"] == prediction["model"] else ""
        lines.append(
            f"| {rank} | {row['display_name']} (`{row['model']}`){marker} | "
            f"{row['elo']:.1f} | {row['metric_value']:.1%} |"
        )
    lines += ["", prediction["guidance"], ""]
    return "\n".join(lines)


def parse_clawbench_csv(text, source_id="clawbench"):
    """Normalize ClawBench leaderboard CSV rows into catalog score dicts."""
    reader = csv.DictReader(io.StringIO(text))
    required = {"model", "harness", "dataset", "pass_rate"}
    require(reader.fieldnames and required.issubset(set(reader.fieldnames)),
            "clawbench csv missing required columns")
    scores = []
    models = {}
    for row in reader:
        model_id = re.sub(r"[^a-zA-Z0-9._-]", "-", row["model"].strip().lower()).strip("-")
        require(identifier(model_id), "invalid imported model id")
        harness = re.sub(r"[^a-zA-Z0-9._-]", "-", row["harness"].strip()) or "unknown"
        require(identifier(harness), "invalid imported harness")
        pass_rate = float(row["pass_rate"])
        # ClawBench publishes percent values.
        metric = pass_rate / 100.0 if pass_rate > 1.0 else pass_rate
        require(0.0 <= metric <= 1.0, "invalid clawbench pass_rate")
        n_tasks = int(row["total"]) if row.get("total") not in (None, "") else None
        dataset = row.get("dataset") or ""
        models[model_id] = {
            "display_name": row["model"],
            "huggingface_id": None,
            "param_count_b": None,
            "size_tier": FRONTIER_TIER,
            "aliases": [row["model"]],
            "family": dataset or "clawbench",
            "notes": f"Imported from ClawBench {dataset} leaderboard row".strip(),
        }
        scores.append({
            "model": model_id,
            "source": source_id,
            "harness": harness,
            "metric_value": round(metric, 6),
            "metric_raw": str(row["pass_rate"]),
            "n_tasks": n_tasks,
            "provenance": "clawbench_leaderboard_csv",
        })
    return models, scores


def _model_id(text):
    value = re.sub(r"[^a-zA-Z0-9._-]", "-", str(text).strip().lower()).strip("-")
    require(identifier(value), "invalid imported model id")
    return value[:96]


def _guess_params_b(name):
    if not name:
        return None
    match = re.search(r"(\d+(?:\.\d+)?)\s*[Bb](?:\b|[\s\-_/.]|$)", name)
    return float(match.group(1)) if match else None


def _http_get(url, timeout_seconds=60, limit_bytes=8 * 1024 * 1024):
    request = urllib.request.Request(url, headers={"User-Agent": "keel-arena-baselines/0.1"})
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            raw = response.read(limit_bytes + 1)
    except urllib.error.URLError as error:
        raise InvalidResult(f"hub snapshot fetch failed: {type(error).__name__}") from error
    require(len(raw) <= limit_bytes, "hub snapshot exceeds size limit")
    return raw


def _parquet_rows(raw_bytes):
    try:
        import pyarrow.parquet as pq  # type: ignore
    except ImportError as error:
        raise InvalidResult(
            "parquet ingest requires optional pyarrow; use shipped JSON snapshots offline"
        ) from error
    table = pq.read_table(io.BytesIO(raw_bytes))
    columns = {name: table.column(name).to_pylist() for name in table.column_names}
    return [
        {key: columns[key][index] for key in columns}
        for index in range(table.num_rows)
    ]


def parse_aa_embed_html(html, include_capability=True):
    """Parse Artificial Analysis public embed HTML into a baseline catalog."""
    require(isinstance(html, str) and html, "aa embed html required")
    parts = html.split('\\"intelligenceIndex\\":')
    require(len(parts) > 1, "aa embed missing intelligenceIndex payloads")
    by_slug = {}
    for part_index, part in enumerate(parts[1:]):
        match = re.match(r"(null|[0-9.eE+-]+)", part)
        if not match:
            continue
        intel = None if match.group(1) == "null" else float(match.group(1))
        window = parts[part_index][-2500:]
        name = None
        for key in ("name", "shortName"):
            found = re.findall(rf'\\"{key}\\":\\"([^\\"]{{2,160}})\\"', window)
            if found:
                name = found[-1]
                break
        slug_found = re.findall(r'\\"slug\\":\\"([^\\"]{2,160})\\"', window)
        short_found = re.findall(r'\\"shortName\\":\\"([^\\"]{2,160})\\"', window)
        slug = slug_found[-1] if slug_found else None
        short_name = short_found[-1] if short_found else name
        scores = {}
        scores_match = re.search(r'\\"scores\\":\{(.*?)\}', part[:8000])
        if scores_match:
            for key_match in re.finditer(
                r'\\"([^\\"]+)\\":(null|[0-9.eE+-]+)', scores_match.group(1)
            ):
                scores[key_match.group(1)] = (
                    None if key_match.group(2) == "null" else float(key_match.group(2))
                )
        if not slug:
            continue
        row = {
            "name": name,
            "short_name": short_name or name,
            "slug": slug,
            "intelligenceIndex": intel,
            "scores": scores,
        }
        current = by_slug.get(slug)

        def rank(item):
            return (
                item["intelligenceIndex"] is not None,
                item["intelligenceIndex"] or -1.0,
                len(item["scores"]),
            )

        if current is None or rank(row) > rank(current):
            by_slug[slug] = row

    metric_map = dict(AA_CODING_METRICS)
    if include_capability:
        metric_map.update(AA_CAPABILITY_METRICS)
    sources = {
        "aa-intelligence": {
            "display_name": "Artificial Analysis Intelligence Index",
            "metric": "intelligence_index_0_100",
            "url": "https://artificialanalysis.ai/leaderboards/models",
            "license_note": HUB_SNAPSHOTS["aa-embed"]["license_note"],
        }
    }
    for metric, source_id in metric_map.items():
        sources[source_id] = {
            "display_name": f"AA {metric}",
            "metric": metric,
            "url": "https://artificialanalysis.ai/leaderboards/models",
            "license_note": HUB_SNAPSHOTS["aa-embed"]["license_note"],
        }
    models = {}
    score_rows = []
    for slug, row in by_slug.items():
        interesting = row["intelligenceIndex"] is not None or any(
            isinstance(row["scores"].get(metric), (int, float))
            and 0.0 <= row["scores"][metric] <= 1.0
            for metric in metric_map
        )
        if not interesting:
            continue
        model_id = _model_id(slug)
        params = _guess_params_b(row.get("short_name") or row.get("name"))
        models[model_id] = {
            "display_name": row.get("short_name") or row["name"] or slug,
            "huggingface_id": None,
            "param_count_b": params,
            "size_tier": size_tier_for(params),
            "aliases": [value for value in (row.get("name"), row.get("short_name"), slug) if value],
            "family": "artificial-analysis",
            "notes": "Imported from Artificial Analysis public embed snapshot",
        }
        if row["intelligenceIndex"] is not None:
            value = max(0.0, min(1.0, float(row["intelligenceIndex"]) / 100.0))
            score_rows.append({
                "model": model_id,
                "source": "aa-intelligence",
                "harness": "aa-default",
                "metric_value": round(value, 6),
                "metric_raw": str(round(row["intelligenceIndex"], 4)),
                "provenance": "aa_public_embed_snapshot",
            })
        for metric, source_id in metric_map.items():
            raw = row["scores"].get(metric)
            if raw is None or not (0.0 <= float(raw) <= 1.0):
                continue
            score_rows.append({
                "model": model_id,
                "source": source_id,
                "harness": "aa-default",
                "metric_value": round(float(raw), 6),
                "metric_raw": str(raw),
                "provenance": "aa_public_embed_snapshot",
            })
    catalog = {
        "schema_version": SCHEMA_VERSION,
        "purpose": "published_snapshot",
        "generated_at": "fetched",
        "notes": (
            "Artificial Analysis public embed snapshot including Intelligence Index "
            "and coding/capability component scores."
        ),
        "sources": sources,
        "models": models,
        "scores": score_rows,
    }
    validate_catalog(catalog)
    return catalog


def parse_bigcodebench_rows(rows):
    sources = {
        "bigcodebench-instruct": {
            "display_name": "BigCodeBench Instruct",
            "hub_dataset": "bigcode/bigcodebench-results",
            "metric": "instruct",
            "url": HUB_SNAPSHOTS["bigcodebench"]["url"],
            "license_note": HUB_SNAPSHOTS["bigcodebench"]["license_note"],
        },
        "bigcodebench-complete": {
            "display_name": "BigCodeBench Complete",
            "hub_dataset": "bigcode/bigcodebench-results",
            "metric": "complete",
            "url": HUB_SNAPSHOTS["bigcodebench"]["url"],
            "license_note": HUB_SNAPSHOTS["bigcodebench"]["license_note"],
        },
    }
    models = {}
    score_rows = []
    for row in rows:
        name = row.get("model")
        require(isinstance(name, str) and name, "bigcodebench row missing model")
        model_id = _model_id(name)
        link = row.get("link") or ""
        huggingface_id = None
        if isinstance(link, str) and "huggingface.co/" in link:
            huggingface_id = link.split("huggingface.co/", 1)[-1].strip("/")
            if not _model_id_ok(huggingface_id):
                huggingface_id = None
        params = row.get("size")
        if params is not None:
            require(finite(params, 0), "invalid bigcodebench size")
        aliases = [name]
        if huggingface_id:
            aliases.extend([huggingface_id, huggingface_id.split("/")[-1]])
        models[model_id] = {
            "display_name": name,
            "huggingface_id": huggingface_id,
            "param_count_b": params,
            "size_tier": size_tier_for(params),
            "aliases": aliases,
            "family": "bigcodebench",
        }
        if row.get("instruct") is not None:
            score_rows.append({
                "model": model_id,
                "source": "bigcodebench-instruct",
                "harness": "bigcodebench",
                "metric_value": round(float(row["instruct"]) / 100.0, 6),
                "metric_raw": str(row["instruct"]),
                "provenance": "bigcodebench_results_parquet",
            })
        if row.get("complete") is not None:
            score_rows.append({
                "model": model_id,
                "source": "bigcodebench-complete",
                "harness": "bigcodebench",
                "metric_value": round(float(row["complete"]) / 100.0, 6),
                "metric_raw": str(row["complete"]),
                "provenance": "bigcodebench_results_parquet",
            })
    catalog = {
        "schema_version": SCHEMA_VERSION,
        "purpose": "published_snapshot",
        "generated_at": "fetched",
        "notes": "BigCodeBench public results parquet snapshot.",
        "sources": sources,
        "models": models,
        "scores": score_rows,
    }
    validate_catalog(catalog)
    return catalog


def parse_open_llm_leaderboard_rows(rows, per_tier_limit=40):
    buckets = {name: [] for name, _, _ in SIZE_TIERS}
    buckets[FRONTIER_TIER] = []
    ranked = sorted(
        (
            row for row in rows
            if isinstance(row.get("fullname"), str) and "/" in row["fullname"]
            and row.get("Average ⬆️") is not None
        ),
        key=lambda row: float(row.get("Average ⬆️") or 0.0),
        reverse=True,
    )
    selected = []
    for row in ranked:
        params = row.get("#Params (B)")
        if isinstance(params, bool):
            params = None
        if params is not None:
            try:
                params = float(params)
            except (TypeError, ValueError):
                params = None
            if params is not None and (params < 0 or params > 1e6 or params != params):
                params = None
        tier = size_tier_for(params)
        if len(buckets[tier]) >= per_tier_limit:
            continue
        buckets[tier].append(row)
        selected.append((row, params, tier))
    models = {}
    score_rows = []
    for row, params, tier in selected:
        fullname = row["fullname"]
        model_id = _model_id(fullname.replace("/", "--"))
        models[model_id] = {
            "display_name": fullname.split("/")[-1],
            "huggingface_id": fullname if _model_id_ok(fullname) else None,
            "param_count_b": params,
            "size_tier": tier,
            "aliases": [fullname, fullname.split("/")[-1]],
            "family": "open-llm-leaderboard",
        }
        average = float(row["Average ⬆️"])
        metric = average / 100.0 if average > 1.5 else average
        metric = max(0.0, min(1.0, metric))
        score_rows.append({
            "model": model_id,
            "source": "open-llm-leaderboard",
            "harness": "open-llm-leaderboard",
            "metric_value": round(metric, 6),
            "metric_raw": str(average),
            "provenance": "open_llm_leaderboard_contents_parquet",
        })
    catalog = {
        "schema_version": SCHEMA_VERSION,
        "purpose": "published_snapshot",
        "generated_at": "fetched",
        "notes": "Size-stratified Open LLM Leaderboard contents snapshot.",
        "sources": {
            "open-llm-leaderboard": {
                "display_name": "Open LLM Leaderboard Average",
                "hub_dataset": "open-llm-leaderboard/contents",
                "metric": "average",
                "url": HUB_SNAPSHOTS["open-llm-leaderboard"]["url"],
                "license_note": HUB_SNAPSHOTS["open-llm-leaderboard"]["license_note"],
            }
        },
        "models": models,
        "scores": score_rows,
    }
    validate_catalog(catalog)
    return catalog


def fetch_hub_snapshot(source_key, timeout_seconds=60):
    """Opt-in download of a known public leaderboard snapshot. Never used by CI."""
    if source_key == "all":
        catalogs = [
            fetch_hub_snapshot(name, timeout_seconds=timeout_seconds)
            for name in ("aa-embed", "clawbench", "bigcodebench", "open-llm-leaderboard")
        ]
        merged = catalogs[0]
        for catalog in catalogs[1:]:
            merged = merge_catalogs(merged, catalog)
        return merged
    require(source_key in HUB_SNAPSHOTS, "unknown hub snapshot source")
    meta = HUB_SNAPSHOTS[source_key]
    if source_key == "clawbench":
        text = _http_get(meta["url"], timeout_seconds=timeout_seconds, limit_bytes=2 * 1024 * 1024).decode("utf-8")
        models, scores = parse_clawbench_csv(text, source_id=meta["source_id"])
        catalog = {
            "schema_version": SCHEMA_VERSION,
            "purpose": "published_snapshot",
            "generated_at": "fetched",
            "notes": "Fetched live from Hugging Face. " + meta["license_note"],
            "sources": {
                meta["source_id"]: {
                    "display_name": meta["display_name"],
                    "hub_dataset": meta.get("hub_dataset"),
                    "metric": meta["metric"],
                    "url": meta["url"],
                    "license_note": meta["license_note"],
                }
            },
            "models": models,
            "scores": scores,
        }
        validate_catalog(catalog)
        return catalog
    if source_key == "aa-embed":
        html = _http_get(
            meta["url"], timeout_seconds=timeout_seconds, limit_bytes=8 * 1024 * 1024
        ).decode("utf-8", "replace")
        return parse_aa_embed_html(html, include_capability=True)
    if source_key == "bigcodebench":
        raw = _http_get(meta["url"], timeout_seconds=timeout_seconds, limit_bytes=4 * 1024 * 1024)
        return parse_bigcodebench_rows(_parquet_rows(raw))
    if source_key == "open-llm-leaderboard":
        raw = _http_get(meta["url"], timeout_seconds=timeout_seconds, limit_bytes=8 * 1024 * 1024)
        return parse_open_llm_leaderboard_rows(_parquet_rows(raw))
    raise InvalidResult("unsupported hub snapshot parser")


def merge_catalogs(base, incoming):
    """Merge models/scores/sources; incoming wins on duplicate score keys."""
    validate_catalog(base)
    validate_catalog(incoming)
    if base["purpose"] == "demonstration" and incoming["purpose"] == "demonstration":
        purpose = "demonstration"
    else:
        purpose = "published_snapshot"
    merged = {
        "schema_version": SCHEMA_VERSION,
        "purpose": purpose,
        "generated_at": incoming.get("generated_at") or base["generated_at"],
        "notes": "\n\n".join(
            part for part in (base.get("notes"), incoming.get("notes")) if part
        )[:8000],
        "sources": {**base["sources"], **incoming["sources"]},
        "models": {**base["models"], **incoming["models"]},
        "scores": [],
    }
    score_map = {}
    for row in base["scores"] + incoming["scores"]:
        key = (row["model"], row["source"], row["harness"])
        score_map[key] = row
    merged["scores"] = list(score_map.values())
    for model in merged["models"].values():
        model["size_tier"] = size_tier_for(model.get("param_count_b"))
    used = {row["model"] for row in merged["scores"]}
    merged["models"] = {
        model_id: model for model_id, model in merged["models"].items() if model_id in used
    }
    validate_catalog(merged)
    return merged
