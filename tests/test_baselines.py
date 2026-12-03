import copy
import json
import subprocess
import sys
import unittest
from pathlib import Path

from keel_arena.baselines import (
    annotate_arena_report,
    compute_baseline_elo,
    list_models,
    load_catalog,
    merge_catalogs,
    parse_aa_embed_html,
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
DEMO = ROOT / "examples/baselines/catalog.demo.json"
MANIFEST = ROOT / "examples/baselines/manifest.json"


class BaselinesTest(unittest.TestCase):
    def setUp(self):
        self.catalog = load_catalog(CATALOG)
        self.demo = load_catalog(DEMO)

    def test_published_catalog_has_aa_and_coding_sources(self):
        self.assertEqual(self.catalog["purpose"], "published_snapshot")
        self.assertGreaterEqual(len(self.catalog["models"]), 100)
        for source in (
            "aa-intelligence",
            "aa-terminalbench-4-1",
            "aa-frontiercode-2-0",
            "clawbench",
            "bigcodebench-instruct",
        ):
            self.assertIn(source, self.catalog["sources"])
        summary = summarize_catalog(self.catalog)
        self.assertTrue(summary["elo_overall"])
        self.assertIn("3-8B", summary["elo_by_size_tier"])

    def test_manifest_and_directory_merge_all_parts(self):
        merged = load_catalog(MANIFEST)
        self.assertEqual(merged["purpose"], "published_snapshot")
        self.assertIn("open-llm-leaderboard", merged["sources"])
        self.assertIn("aa-gpqa-diamond", merged["sources"])
        self.assertGreater(len(merged["models"]), len(self.catalog["models"]))
        from_dir = load_catalog(ROOT / "examples/baselines")
        self.assertEqual(len(from_dir["scores"]), len(merged["scores"]))

    def test_demo_fixture_and_resolution(self):
        self.assertEqual(self.demo["purpose"], "demonstration")
        self.assertEqual(size_tier_for(7.6), "3-8B")
        self.assertEqual(
            resolve_model(self.demo, "Qwen/Qwen2.5-Coder-7B-Instruct"),
            "qwen2.5-coder-7b-instruct",
        )
        prediction = predict_model(self.demo, "demo-edge-4b")
        self.assertEqual(prediction["size_tier"], "3-8B")

    def test_annotate_arena_report(self):
        report = summarize(load(ROOT / "examples/synthetic-gauntlet-results.json"))
        annotated = annotate_arena_report(report, self.demo)
        context = annotated["baseline_context"]["contestants"]
        self.assertTrue(context["demo-edge-4b"]["matched"])
        self.assertTrue(context["demo-edge-2b"]["matched"])

    def test_reject_mismatched_size_tier(self):
        bad = copy.deepcopy(self.demo)
        bad["models"]["smollm2-1.7b-instruct"]["size_tier"] = "70B-plus"
        with self.assertRaises(InvalidResult):
            validate_catalog(bad)

    def test_clawbench_and_aa_parsers(self):
        csv_text = (
            "model,harness,dataset,passed,total,pass_rate,reward_rate,wall_hours\n"
            "glm-5.1,hermes,v2,24,130,48.46,18.46,\n"
            "gpt-5.5,hermes,v2,9,81,48.15,11.11,\n"
        )
        models, scores = parse_clawbench_csv(csv_text)
        self.assertEqual(models["glm-5.1"]["size_tier"], "frontier")
        self.assertAlmostEqual(scores[0]["metric_value"], 0.4846)

        html = (
            'prefix\\"name\\":\\"Claude Test\\"'
            '\\"shortName\\":\\"Claude Test\\"'
            '\\"slug\\":\\"claude-test\\"'
            'mid\\"intelligenceIndex\\":42.5,'
            '\\"scores\\":{\\"terminalbench-4-1\\":0.31,\\"frontiercode-2-0\\":0.22,'
            '\\"livecodebench\\":0.4,\\"scicode\\":0.5}'
        )
        parsed = parse_aa_embed_html(html, include_capability=False)
        self.assertEqual(parsed["purpose"], "published_snapshot")
        self.assertIn("aa-intelligence", parsed["sources"])
        self.assertIn("claude-test", parsed["models"])
        intel = next(
            row for row in parsed["scores"]
            if row["source"] == "aa-intelligence"
        )
        self.assertAlmostEqual(intel["metric_value"], 0.425)

    def test_merge_prefers_published_snapshot(self):
        incoming = {
            "schema_version": 1,
            "purpose": "published_snapshot",
            "generated_at": "2026-12-03",
            "sources": {
                "clawbench": {
                    "display_name": "ClawBench",
                    "metric": "pass_rate",
                }
            },
            "models": {
                "glm-5.1": {
                    "display_name": "GLM-5.1",
                    "param_count_b": None,
                    "size_tier": "frontier",
                }
            },
            "scores": [{
                "model": "glm-5.1",
                "source": "clawbench",
                "harness": "hermes",
                "metric_value": 0.48,
                "provenance": "test",
            }],
        }
        validate_catalog(incoming)
        merged = merge_catalogs(self.demo, incoming)
        self.assertEqual(merged["purpose"], "published_snapshot")
        self.assertIn("glm-5.1", merged["models"])

    def test_cli_published_baselines_and_predict(self):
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

        board = subprocess.run(
            [
                sys.executable, "-m", "keel_arena", "baselines",
                "--baselines", str(CATALOG),
                "--format", "markdown",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("published_snapshot", board.stdout)
        self.assertIn("Artificial Analysis", board.stdout)

        predicted = subprocess.run(
            [
                sys.executable, "-m", "keel_arena", "predict",
                "--baselines", str(DEMO),
                "--model", "demo-edge-4b",
                "--format", "markdown",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("Baseline prediction", predicted.stdout)


if __name__ == "__main__":
    unittest.main()
