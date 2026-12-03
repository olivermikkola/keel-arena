import copy
import json
import unittest
from pathlib import Path

from keel_arena.baselines import (
    annotate_arena_report,
    compute_baseline_elo,
    list_models,
    load_catalog,
    merge_catalogs,
    parse_clawbench_csv,
    predict_model,
    resolve_model,
    size_tier_for,
    summarize_catalog,
    validate_catalog,
)
from keel_arena.results import InvalidResult, load, summarize

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "examples/baselines/catalog.json"


class BaselinesTest(unittest.TestCase):
    def setUp(self):
        self.catalog = load_catalog(CATALOG)

    def test_demo_catalog_loads_and_ranks(self):
        summary = summarize_catalog(self.catalog)
        self.assertEqual(summary["purpose"], "demonstration")
        self.assertGreaterEqual(summary["model_count"], 8)
        self.assertIn("terminal-bench", summary["sources"])
        self.assertIn("deepswe", summary["sources"])
        self.assertIn("clawbench", summary["sources"])
        overall = list(summary["elo_overall"])
        self.assertTrue(overall)
        # Higher composite models should outrank the 1.7B demo model overall.
        self.assertNotEqual(overall[0], "smollm2-1.7b-instruct")
        self.assertIn("3-8B", summary["elo_by_size_tier"])

    def test_size_tiers_and_resolution(self):
        self.assertEqual(size_tier_for(1.7), "lt-3B")
        self.assertEqual(size_tier_for(7.6), "3-8B")
        self.assertEqual(size_tier_for(14.7), "8-32B")
        self.assertEqual(size_tier_for(None), "frontier")
        self.assertEqual(
            resolve_model(self.catalog, "Qwen/Qwen2.5-Coder-7B-Instruct"),
            "qwen2.5-coder-7b-instruct",
        )
        self.assertEqual(resolve_model(self.catalog, "demo-edge-4b"), "qwen2.5-coder-7b-instruct")
        self.assertEqual(resolve_model(self.catalog, "bonsai-9b"), "bonsai-9b")

    def test_predict_and_list_filters(self):
        prediction = predict_model(self.catalog, "Qwen/Qwen2.5-Coder-7B-Instruct")
        self.assertEqual(prediction["size_tier"], "3-8B")
        self.assertGreaterEqual(prediction["size_tier_count"], 2)
        self.assertIn("terminal-bench", prediction["scores"])
        listed = list_models(self.catalog, size_tier="3-8B")
        self.assertTrue(all(row["size_tier"] == "3-8B" for row in listed["models"]))
        board = compute_baseline_elo(self.catalog, source_id="clawbench", size_tier="frontier")
        self.assertIn("claude-opus-4-7", board)

    def test_annotate_arena_report(self):
        report = summarize(load(ROOT / "examples/synthetic-gauntlet-results.json"))
        annotated = annotate_arena_report(report, self.catalog)
        context = annotated["baseline_context"]["contestants"]
        self.assertTrue(context["demo-edge-4b"]["matched"])
        self.assertTrue(context["demo-edge-2b"]["matched"])
        self.assertEqual(context["demo-edge-4b"]["size_tier"], "3-8B")

    def test_reject_mismatched_size_tier(self):
        bad = copy.deepcopy(self.catalog)
        bad["models"]["smollm2-1.7b-instruct"]["size_tier"] = "70B-plus"
        with self.assertRaises(InvalidResult):
            validate_catalog(bad)

    def test_clawbench_csv_import_and_merge(self):
        csv_text = (
            "model,harness,dataset,passed,total,pass_rate,reward_rate,wall_hours\n"
            "glm-5.1,hermes,v2,24,130,48.46,18.46,\n"
            "gpt-5.5,hermes,v2,9,81,48.15,11.11,\n"
        )
        models, scores = parse_clawbench_csv(csv_text)
        self.assertEqual(models["glm-5.1"]["size_tier"], "frontier")
        self.assertAlmostEqual(scores[0]["metric_value"], 0.4846)
        incoming = {
            "schema_version": 1,
            "purpose": "published_snapshot",
            "generated_at": "2026-06-03",
            "sources": {
                "clawbench": {
                    "display_name": "ClawBench",
                    "metric": "pass_rate",
                    "hub_dataset": "NAIL-Group/ClawBench",
                }
            },
            "models": models,
            "scores": scores,
        }
        validate_catalog(incoming)
        merged = merge_catalogs(self.catalog, incoming)
        self.assertEqual(merged["purpose"], "demonstration")
        self.assertGreaterEqual(len(merged["scores"]), len(self.catalog["scores"]))

    def test_cli_baselines_and_predict(self):
        import subprocess
        import sys

        listed = subprocess.run(
            [
                sys.executable, "-m", "keel_arena", "list-models",
                "--baselines", str(CATALOG), "--size-tier", "3-8B",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        payload = json.loads(listed.stdout)
        self.assertGreaterEqual(payload["count"], 1)

        predicted = subprocess.run(
            [
                sys.executable, "-m", "keel_arena", "predict",
                "--baselines", str(CATALOG),
                "--model", "demo-edge-4b",
                "--format", "markdown",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("Baseline prediction", predicted.stdout)
        self.assertIn("3-8B", predicted.stdout)

        reported = subprocess.run(
            [
                sys.executable, "-m", "keel_arena", "report",
                str(ROOT / "examples/synthetic-gauntlet-results.json"),
                "--baselines", str(CATALOG),
                "--format", "markdown",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("External baseline context", reported.stdout)


if __name__ == "__main__":
    unittest.main()
