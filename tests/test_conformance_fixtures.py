import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFORMANCE_DIR = ROOT / "conformance"
FIXTURES_DIR = CONFORMANCE_DIR / "fixtures"

VALID_CATEGORIES = {
    "basic",
    "streaming",
    "thinking",
    "escaping",
    "fencing",
    "parse_error",
    "veto",
}
VALID_KINDS = {"calls", "plain_text", "parse_error", "veto"}
VALID_ERROR_KINDS = {"unclosed_tag", "malformed_call"}


class ConformanceFixturesTests(unittest.TestCase):
    def test_readme_exists(self):
        readme = CONFORMANCE_DIR / "README.md"
        self.assertTrue(readme.is_file(), "conformance/README.md must exist")
        self.assertIn("<tool_call>", readme.read_text(encoding="utf-8"))

    def test_fixtures_follow_schema(self):
        paths = sorted(FIXTURES_DIR.glob("*.json"))
        self.assertGreaterEqual(len(paths), 20, "expected full conformance fixture set")

        seen_ids = set()
        seen_kinds = set()
        for path in paths:
            with self.subTest(fixture=path.name):
                data = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(data.get("schema_version"), 1)
                fid = data.get("id")
                self.assertIsInstance(fid, str)
                self.assertTrue(fid and fid not in seen_ids, f"duplicate or empty id: {fid}")
                seen_ids.add(fid)

                self.assertIsInstance(data.get("title"), str)
                self.assertTrue(data["title"].strip())
                self.assertIn(data.get("category"), VALID_CATEGORIES)
                self.assertIsInstance(data.get("description"), str)
                self.assertTrue(data["description"].strip())

                inp = data.get("input")
                self.assertIsInstance(inp, dict)
                chunks = inp.get("chunks")
                self.assertIsInstance(chunks, list)
                self.assertGreaterEqual(len(chunks), 1)
                for chunk in chunks:
                    self.assertIsInstance(chunk, str)

                exp = data.get("expected")
                self.assertIsInstance(exp, dict)
                kind = exp.get("kind")
                self.assertIn(kind, VALID_KINDS)
                seen_kinds.add(kind)

                if kind == "calls":
                    calls = exp.get("calls")
                    self.assertIsInstance(calls, list)
                    self.assertGreaterEqual(len(calls), 1)
                    if "text" in exp:
                        self.assertIsInstance(exp["text"], str)
                    for call in calls:
                        self.assertIsInstance(call, dict)
                        self.assertIsInstance(call.get("name"), str)
                        self.assertTrue(call["name"])
                        args = call.get("arguments")
                        self.assertIsInstance(args, dict)
                        for k, v in args.items():
                            self.assertIsInstance(k, str)
                            self.assertIsInstance(v, str)
                elif kind == "plain_text":
                    self.assertIsInstance(exp.get("text"), str)
                    self.assertNotIn("calls", exp)
                elif kind == "parse_error":
                    self.assertIn(exp.get("error_kind"), VALID_ERROR_KINDS)
                elif kind == "veto":
                    self.assertIsInstance(exp.get("tool_name"), str)
                    self.assertTrue(exp["tool_name"])
                    self.assertIsInstance(exp.get("category"), str)
                    self.assertTrue(exp["category"])
                    if "matched_pattern" in exp:
                        self.assertIsInstance(exp["matched_pattern"], str)

        self.assertEqual(seen_kinds, VALID_KINDS, "fixtures must cover all 4 outcome kinds")


if __name__ == "__main__":
    unittest.main()
