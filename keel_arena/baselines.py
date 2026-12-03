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
KNOWN_SOURCES = ("terminal-bench", "deepswe", "clawbench")
DEFAULT_K = 32.0
DEFAULT_INITIAL = 1500.0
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


def load_catalog(path):
    with Path(path).open("rb") as source:
        raw = source.read(16 * 1024 * 1024 + 1)
    require(len(raw) <= 16 * 1024 * 1024, "input exceeds 16 MiB")
    data = json.loads(raw, object_pairs_hook=_object)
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
        require(isinstance(data["notes"], str) and len(data["notes"]) <= 4000, "invalid notes")

    sources = data.get("sources")
    require(isinstance(sources, dict) and sources, "sources required")
    require(len(sources) <= 32, "too many sources")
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
            require(isinstance(source.get(key), str) and 1 <= len(source[key]) <= 120,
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
    require(len(models) <= 512, "too many models")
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
        require(isinstance(model.get("display_name"), str) and 1 <= len(model["display_name"]) <= 120,
                "invalid model.display_name")
        if "huggingface_id" in model and model["huggingface_id"] is not None:
            require(_model_id_ok(model["huggingface_id"]), "invalid huggingface_id")
        if "param_count_b" in model and model["param_count_b"] is not None:
            require(finite(model["param_count_b"], 0) and model["param_count_b"] <= 1e6,
                    "invalid param_count_b")
        expected_tier = size_tier_for(model.get("param_count_b"))
        require(model.get("size_tier") == expected_tier, "size_tier must match param_count_b")
        if "aliases" in model:
            require(isinstance(model["aliases"], list) and len(model["aliases"]) <= 32,
                    "invalid aliases")
            for alias in model["aliases"]:
                require(isinstance(alias, str) and 1 <= len(alias) <= 120, "invalid alias")
        if "family" in model:
            require(isinstance(model["family"], str) and len(model["family"]) <= 80, "invalid family")
        if "notes" in model:
            require(isinstance(model["notes"], str) and len(model["notes"]) <= 400, "invalid notes")

    scores = data.get("scores")
    require(isinstance(scores, list) and scores, "scores required")
    require(len(scores) <= 10000, "too many scores")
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
    lines = [
        f"# Baseline prediction: {prediction['display_name']}",
        "",
        f"Query: `{prediction['query']}`",
        f"Catalog model: `{prediction['model']}`",
        f"Purpose: **{prediction['purpose']}**",
        "",
        f"- Size tier: **{prediction['size_tier']}** "
        f"({prediction['param_count_b'] if prediction['param_count_b'] is not None else 'unknown'}B)",
        f"- Overall Elo: **{prediction['elo']:.1f}** "
        f"(rank {prediction['overall_rank']}/{prediction['overall_count']})",
        f"- Size-tier Elo rank: **{prediction['size_tier_rank']}/"
        f"{prediction['size_tier_count']}**",
        f"- Composite metric: "
        f"{'unknown' if prediction['composite_metric'] is None else f'{prediction['composite_metric']:.1%}'}",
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


def fetch_hub_snapshot(source_key, timeout_seconds=30):
    """Opt-in download of a known public leaderboard snapshot. Never used by CI."""
    require(source_key in HUB_SNAPSHOTS, "unknown hub snapshot source")
    meta = HUB_SNAPSHOTS[source_key]
    request = urllib.request.Request(
        meta["url"],
        headers={"User-Agent": "keel-arena-baselines/0.1"},
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout_seconds) as response:
            raw = response.read(2 * 1024 * 1024 + 1)
    except urllib.error.URLError as error:
        raise InvalidResult(f"hub snapshot fetch failed: {type(error).__name__}") from error
    require(len(raw) <= 2 * 1024 * 1024, "hub snapshot exceeds 2 MiB")
    text = raw.decode("utf-8")
    if source_key == "clawbench":
        models, scores = parse_clawbench_csv(text, source_id=meta["source_id"])
        catalog = {
            "schema_version": SCHEMA_VERSION,
            "purpose": "published_snapshot",
            "generated_at": "fetched",
            "notes": (
                "Fetched live from Hugging Face. Review before publishing. "
                + meta["license_note"]
            ),
            "sources": {
                meta["source_id"]: {
                    "display_name": meta["display_name"],
                    "hub_dataset": meta["hub_dataset"],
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
    raise InvalidResult("unsupported hub snapshot parser")


def merge_catalogs(base, incoming):
    """Merge models/scores/sources; incoming wins on duplicate score keys."""
    validate_catalog(base)
    validate_catalog(incoming)
    merged = {
        "schema_version": SCHEMA_VERSION,
        "purpose": (
            "demonstration"
            if "demonstration" in (base["purpose"], incoming["purpose"])
            else "published_snapshot"
        ),
        "generated_at": incoming.get("generated_at") or base["generated_at"],
        "notes": "\n\n".join(
            part for part in (base.get("notes"), incoming.get("notes")) if part
        )[:4000],
        "sources": {**base["sources"], **incoming["sources"]},
        "models": {**base["models"], **incoming["models"]},
        "scores": [],
    }
    score_map = {}
    for row in base["scores"] + incoming["scores"]:
        key = (row["model"], row["source"], row["harness"])
        score_map[key] = row
    merged["scores"] = list(score_map.values())
    # Recompute size tiers for safety.
    for model in merged["models"].values():
        model["size_tier"] = size_tier_for(model.get("param_count_b"))
    validate_catalog(merged)
    return merged
