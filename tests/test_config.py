import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from prompt_slim.cli import main
from prompt_slim.config import load_config
from prompt_slim.core import analyze


class ConfigTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = os.getcwd()
        os.chdir(self.tmp.name)
        self.addCleanup(self.cleanup)
        self.prompt = Path("prompt.md")
        self.prompt.write_text("Write like a human.\nAs needed, include examples.\n", encoding="utf-8")

    def cleanup(self):
        os.chdir(self.old)
        self.tmp.cleanup()

    def config(self, data, name=".prompt-slim.json"):
        Path(name).write_text(json.dumps(data), encoding="utf-8")
        return name

    def run_cli(self, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(list(args))
        return code, out.getvalue(), err.getvalue()

    def findings(self, *args):
        code, out, err = self.run_cli("prompt.md", "--format", "json", *args)
        self.assertIn(code, (0, 1), err)
        return json.loads(out)["findings"]

    def test_autodiscovery_custom_and_allowed_phrases(self):
        self.config({"vague_phrases": ["write like a human"], "allowed_phrases": ["as needed"]})
        fs = self.findings()
        self.assertEqual([(f["code"], f["line"]) for f in fs], [("PS004", 1)])
        self.assertIn("Write like a human", fs[0]["message"])
        fs = self.findings("--no-config")
        self.assertEqual([f["line"] for f in fs], [2])

    def test_literal_matching_and_unicode(self):
        self.config({"vague_phrases": ["C++", "適当に"], "ritual_phrases": ["abracadabra"]})
        cfg = load_config()
        report = analyze("Use c++ for this.\n適当に回答してください。\nABRACADABRA now.\nabracadabras", config=cfg)
        self.assertEqual([(f.code, f.line) for f in report.findings],
                         [("PS004", 1), ("PS004", 2), ("PS005", 3)])

    def test_cli_overrides_and_ignore(self):
        self.config({"max_tokens": 1, "min_score": 100, "ignore": ["PS004"], "vague_phrases": ["write like a human"]})
        fs = self.findings()
        self.assertEqual([f["code"] for f in fs], ["PS001"])
        self.assertEqual(self.findings("--max-tokens", "1000", "--ignore", "PS001"), [])
        self.assertEqual(self.run_cli("prompt.md")[0], 1)
        self.assertEqual(self.run_cli("prompt.md", "--max-tokens", "1000", "--min-score", "0")[0], 0)

    def test_strict_config(self):
        self.config({"strict": True})
        self.assertEqual(self.run_cli("prompt.md")[0], 1)
        self.assertEqual(self.run_cli("prompt.md", "--no-config")[0], 0)

    def test_custom_contradictions(self):
        self.config({"contradictions": [{"first": "use tables", "second": "avoid tables", "label": "tables"}]})
        self.prompt.write_text("Use tables for schedules.\nAvoid tables in customer messages.\n")
        code, out, err = self.run_cli("prompt.md", "--format", "json")
        self.assertEqual(code, 1, err)
        self.assertTrue(any(f["code"] == "PS003" for f in json.loads(out)["findings"]))

    def test_explicit_config_and_ambiguous_discovery(self):
        self.config({}, "custom.json")
        self.config({"max_tokens": 10})
        Path(".prompt-slim.toml").write_text("max_tokens = 20\n")
        self.assertEqual(self.run_cli("prompt.md")[0], 2)
        self.assertEqual(self.run_cli("prompt.md", "--config", "custom.json")[0], 0)

    @unittest.skipUnless(sys.version_info >= (3, 11), "TOML requires Python 3.11")
    def test_toml(self):
        Path(".prompt-slim.toml").write_text(
            'max_tokens = 42\nvague_phrases = ["write like a human"]\n'
            '[[contradictions]]\nfirst = "use tables"\nsecond = "avoid tables"\n')
        cfg = load_config()
        self.assertEqual(cfg.max_tokens, 42)
        self.assertEqual(cfg.vague_phrases, ["write like a human"])
        self.assertEqual(len(cfg.contradictions), 1)

    def test_invalid_configurations(self):
        bad = [
            [], {"unknown": 1}, {"max_tokens": 0}, {"max_tokens": True},
            {"min_score": 101}, {"strict": "yes"}, {"ignore": ["PS999"]},
            {"vague_phrases": "hello"}, {"ritual_phrases": [""]},
            {"contradictions": {}}, {"contradictions": [{"first": "a"}]},
            {"contradictions": [{"first": "same", "second": "same"}]},
        ]
        for data in bad:
            with self.subTest(data=data):
                self.config(data)
                code, _, err = self.run_cli("prompt.md")
                self.assertEqual(code, 2)
                self.assertIn("prompt-slim:", err)
        Path(".prompt-slim.json").write_text("{")
        self.assertEqual(self.run_cli("prompt.md")[0], 2)
        self.assertEqual(self.run_cli("prompt.md", "--config", "missing.json")[0], 2)

    def test_trim_uses_configuration(self):
        self.config({"ritual_phrases": ["imagine a competition"], "allowed_phrases": ["take a deep breath"]})
        self.prompt.write_text("Imagine a competition.\nTake a deep breath.\nExplain the return policy.\n")
        code, out, err = self.run_cli("trim", "prompt.md", "--quiet")
        self.assertEqual(code, 0, err)
        self.assertEqual(out, "Take a deep breath.\nExplain the return policy.\n")

    def test_outputs_cannot_overwrite_configuration(self):
        name = self.config({"max_tokens": 100})
        original = Path(name).read_text()
        for args in [
            ("prompt.md", "--report", name),
            ("prompt.md", "--extract-rules", name),
            ("trim", "prompt.md", "--output", name, "--force"),
        ]:
            with self.subTest(args=args):
                self.assertEqual(self.run_cli(*args)[0], 2)
                self.assertEqual(Path(name).read_text(), original)
