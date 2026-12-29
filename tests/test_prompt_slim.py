import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from prompt_slim.core import analyze, check_output, extract_rules, rules_to_config, split_units  # noqa: E402
from prompt_slim.cli import main  # noqa: E402

EX = ROOT / "examples"


def codes(text, **kw):
    return [f.code for f in analyze(text, **kw).findings]


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        rc = main(argv)
    return rc, out.getvalue(), err.getvalue()


class SplitTests(unittest.TestCase):
    def test_bullets_and_sentences(self):
        units = split_units("# Title\n\nBe brief. Be kind.\n- First rule\n* Second rule\n1. Third rule\n")
        self.assertEqual([u.text for u in units], ["Be brief.", "Be kind.", "First rule", "Second rule", "Third rule"])
        self.assertEqual(units[2].line, 4)
        self.assertEqual(units[0].section, "Title")

    def test_code_fences_skipped(self):
        units = split_units("Intro line.\n@@@\nBe concise. Provide detailed output.\n@@@\nOutro.\n".replace("@@@", chr(96) * 3))
        self.assertEqual([u.text for u in units], ["Intro line.", "Outro."])

    def test_xml_tags_are_sections(self):
        units = split_units("<rules>\nDo the thing.\n</rules>\n")
        self.assertEqual(len(units), 1)
        self.assertEqual(units[0].section, "rules")


class CheckTests(unittest.TestCase):
    def test_length(self):
        text = "word " * 2000
        self.assertIn("PS001", codes(text))
        self.assertNotIn("PS001", codes(text, max_tokens=5000))
        f = [x for x in analyze(text).findings if x.code == "PS001"][0]
        self.assertEqual(f.severity, "error")

    def test_exact_duplicate(self):
        c = codes("- Always greet the customer by name.\n- Always greet the customer by name.\n")
        self.assertIn("PS002", c)

    def test_near_duplicate(self):
        c = codes("- Always greet the customer by their first name.\n- Always greet customers by first name.\n")
        self.assertIn("PS002", c)

    def test_negation_is_not_duplicate(self):
        c = codes("- Always use markdown in replies.\n- Never use markdown in replies.\n")
        self.assertNotIn("PS002", c)
        self.assertIn("PS003", c)

    def test_contradiction_concise_detailed(self):
        self.assertIn("PS003", codes("Be concise in every reply.\nProvide a detailed, comprehensive explanation.\n"))

    def test_contradiction_required_and_forbidden(self):
        rep = analyze("Always include the word summary.\nNever include the word summary.\n")
        msgs = [f.message for f in rep.findings if f.code == "PS003"]
        self.assertTrue(any("summary" in m for m in msgs))

    def test_no_contradiction_when_consistent(self):
        self.assertNotIn("PS003", codes("Be concise.\nUse short sentences.\n"))

    def test_vague(self):
        self.assertIn("PS004", codes("Always be helpful and follow best practices.\n"))
        self.assertIn("PS004", codes("- Use your best judgment.\n"))

    def test_ritual(self):
        self.assertIn("PS005", codes("Think step by step before answering.\n"))
        self.assertIn("PS005", codes("Double-check your work before responding.\n"))
        self.assertIn("PS005", codes("You are a world-class copywriter.\n"))

    def test_shouting(self):
        self.assertIn("PS006", codes("- NEVER USE EXCLAMATION MARKS!!\n"))

    def test_placeholder_not_shouting(self):
        c = codes('Sign off with "Thanks, [YOUR NAME]".\n')
        self.assertIn("PS010", c)
        self.assertNotIn("PS006", c)

    def test_placeholders(self):
        self.assertIn("PS010", codes("Summarize {{document}} for me.\n"))
        self.assertIn("PS010", codes("The product is TODO.\n"))

    def test_pressure(self):
        self.assertIn("PS008", codes("I'll tip you $200 for a perfect answer.\n"))

    def test_negative_only_and_share(self):
        text = "\n".join(["- Do not apologize.", "- Never mention competitors.", "- Avoid filler words.",
                          "- Don't repeat the question.", "- Do not use emojis.", "- Avoid jargon."])
        c = codes(text)
        self.assertIn("PS007", c)
        self.assertIn("PS011", c)

    def test_negative_with_alternative_not_flagged(self):
        self.assertNotIn("PS007", codes("- Don't use jargon; instead use plain words.\n"))

    def test_clean_prompt_scores_high(self):
        rep = analyze((EX / "lean_system_prompt.md").read_text())
        self.assertGreaterEqual(rep.score, 95)
        self.assertEqual(rep.counts()["error"], 0)

    def test_bloated_example_has_errors(self):
        rep = analyze((EX / "bloated_system_prompt.md").read_text())
        self.assertGreaterEqual(rep.counts()["error"], 2)
        self.assertLess(rep.score, 60)

    def test_score_bounds(self):
        rep = analyze((EX / "bloated_system_prompt.md").read_text())
        self.assertTrue(0 <= rep.score <= 100)


class ExtractTests(unittest.TestCase):
    def rules(self, text):
        return {(r.kind, r.value if not isinstance(r.value, list) else tuple(r.value)) for r in extract_rules(split_units(text))}

    def test_banned_quoted(self):
        self.assertIn(("banned_phrase", "delve"), self.rules('Don\'t use the word "delve".'))
        self.assertIn(("banned_phrase", "certainly"), self.rules('Avoid the phrase "certainly".'))
        self.assertIn(("banned_phrase", "unfortunately"), self.rules('Never say "unfortunately".'))

    def test_banned_list(self):
        r = self.rules("Banned phrases: seamless, elevate, game-changer")
        for w in ("seamless", "elevate", "game-changer"):
            self.assertIn(("banned_phrase", w), r)

    def test_required(self):
        self.assertIn(("required_phrase", "order"), self.rules('Always include the word "order".'))

    def test_limits(self):
        self.assertIn(("max_words", 80), self.rules("Keep answers under 80 words."))
        self.assertIn(("max_chars", 280), self.rules("Reply in at most 280 characters."))
        self.assertIn(("max_sentences", 3), self.rules("Answer in at most 3 sentences."))
        self.assertIn(("max_sentences", 2), self.rules("Answer in two sentences."))

    def test_formats_and_symbols(self):
        self.assertIn(("format", "json"), self.rules("Return only valid JSON."))
        self.assertIn(("format", "plain_text"), self.rules("Do not use markdown."))
        self.assertIn(("no_emoji", True), self.rules("Do not use emojis."))
        self.assertIn(("max_em_dashes", 1), self.rules("Use at most 1 em dash."))
        self.assertIn(("max_em_dashes", 0), self.rules("Never use em dashes."))
        self.assertIn(("max_exclamations", 0), self.rules("NEVER USE EXCLAMATION MARKS!!"))

    def test_config_merges_strictest(self):
        cfg = rules_to_config(extract_rules(split_units("Keep it under 80 words.\nKeep it under 50 words.\n")))
        self.assertEqual(cfg["max_words"], 50)


class OutputCheckTests(unittest.TestCase):
    cfg = {
        "banned_phrases": ["delve", "seamless"],
        "required_phrases": ["order"],
        "max_words": 10,
        "max_sentences": 2,
        "max_em_dashes": 0,
        "max_exclamations": 0,
        "no_emoji": True,
        "formats": ["json"],
    }

    def test_violations(self):
        rules = {v.rule for v in check_output("Certainly! Let me delve into this \u2014 seamless \U0001F60A", self.cfg)}
        self.assertEqual(rules, {"banned_phrase", "required_phrase", "max_em_dashes", "max_exclamations", "no_emoji", "format"})

    def test_word_boundary(self):
        vs = check_output('{"order": "delves"}', {"banned_phrases": ["delve"]})
        self.assertEqual(vs, [])

    def test_json_fence_ok(self):
        fence = chr(96) * 3
        vs = check_output(fence + 'json\n{"a": 1}\n' + fence, {"formats": ["json"]})
        self.assertEqual(vs, [])

    def test_plain_text(self):
        self.assertTrue(check_output("## Heading\ntext", {"formats": ["plain_text"]}))
        self.assertFalse(check_output("Just plain text.", {"formats": ["plain_text"]}))

    def test_limits(self):
        vs = check_output("one two three four. five six. seven.", {"max_words": 3, "max_sentences": 2})
        self.assertEqual({v.rule for v in vs}, {"max_words", "max_sentences"})

    def test_good_output_passes(self):
        cfg = json.loads("{}")
        cfg.update({"banned_phrases": ["delve"], "formats": ["json"], "required_phrases": ["order"]})
        self.assertEqual(check_output((EX / "output_good.json").read_text(), cfg), [])


class CliTests(unittest.TestCase):
    def test_exit_codes(self):
        rc, out, _ = run([str(EX / "lean_system_prompt.md")])
        self.assertEqual(rc, 0)
        self.assertIn("score", out)
        rc, _, _ = run([str(EX / "bloated_system_prompt.md")])
        self.assertEqual(rc, 1)

    def test_strict_and_min_score(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "p.txt"
            p.write_text("Always be helpful.\n")
            self.assertEqual(run([str(p)])[0], 0)
            self.assertEqual(run([str(p), "--strict"])[0], 1)
            self.assertEqual(run([str(p), "--min-score", "99"])[0], 1)

    def test_json_output(self):
        rc, out, _ = run([str(EX / "bloated_system_prompt.md"), "--format", "json"])
        data = json.loads(out)
        self.assertIn("findings", data)
        self.assertIn("extracted_rules", data)
        rc, out, _ = run([str(EX), "--format", "json"])
        self.assertIsInstance(json.loads(out), list)

    def test_markdown_html_report(self):
        with tempfile.TemporaryDirectory() as d:
            md = Path(d) / "r.md"
            run([str(EX / "bloated_system_prompt.md"), "--format", "markdown", "--report", str(md)])
            self.assertIn("| Line |", md.read_text())
            rc, out, _ = run([str(EX / "bloated_system_prompt.md"), "--format", "html"])
            self.assertIn("<table>", out)

    def test_ignore_and_quiet(self):
        rc, out, _ = run([str(EX / "bloated_system_prompt.md"), "--ignore", "PS003"])
        self.assertEqual(rc, 0)
        self.assertNotIn("PS003", out)
        _, out, _ = run([str(EX / "bloated_system_prompt.md"), "--quiet"])
        self.assertNotRegex(out, r"\s info\s+PS")

    def test_directory(self):
        rc, out, _ = run([str(EX)])
        self.assertIn("bloated_system_prompt.md", out)
        self.assertIn("lean_system_prompt.md", out)
        self.assertIn("average score", out)

    def test_stdin(self):
        old = sys.stdin
        sys.stdin = io.StringIO("Be concise.\n")
        try:
            rc, out, _ = run(["-"])
        finally:
            sys.stdin = old
        self.assertEqual(rc, 0)
        self.assertIn("<stdin>", out) if "<stdin>" in out else self.assertIn("-", out)

    def test_missing_file(self):
        rc, _, err = run(["/nonexistent/prompt.md"])
        self.assertEqual(rc, 2)
        self.assertIn("no such file", err)

    def test_no_args_shows_help(self):
        rc, out, _ = run([])
        self.assertEqual(rc, 2)
        self.assertIn("usage", out)

    def test_list_codes_and_version(self):
        rc, out, _ = run(["--list-codes"])
        self.assertEqual(rc, 0)
        self.assertIn("PS009", out)
        with self.assertRaises(SystemExit) as cm:
            run(["--version"])
        self.assertEqual(cm.exception.code, 0)

    def test_extract_and_check_roundtrip(self):
        with tempfile.TemporaryDirectory() as d:
            rules = Path(d) / "rules.json"
            run([str(EX / "bloated_system_prompt.md"), "--extract-rules", str(rules)])
            cfg = json.loads(rules.read_text())
            self.assertIn("delve", cfg["banned_phrases"])
            rc, out, _ = run(["check", "--rules", str(rules), str(EX / "output_bad.txt"), str(EX / "output_good.json")])
            self.assertEqual(rc, 1)
            self.assertIn("FAIL  " + str(EX / "output_bad.txt"), out)
            self.assertIn("PASS  " + str(EX / "output_good.json"), out)
            rc, out, _ = run(["check", "--rules", str(rules), str(EX / "output_bad.txt"), "--format", "json"])
            self.assertFalse(json.loads(out)[0]["passed"])

    def test_check_bad_rules(self):
        rc, _, err = run(["check", "--rules", "/nonexistent.json", str(EX / "output_bad.txt")])
        self.assertEqual(rc, 2)


if __name__ == "__main__":
    unittest.main()
