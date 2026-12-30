import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from prompt_slim.trim import trim
from prompt_slim.cli import main
import io
from contextlib import redirect_stderr, redirect_stdout


def run(args):
    out, err = io.StringIO(), io.StringIO()
    with redirect_stdout(out), redirect_stderr(err):
        code = main(args)
    return code, out.getvalue(), err.getvalue()


class TrimTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.src = self.dir / "prompt.md"
        self.original = "- Greet the customer by name.\n- Greet the customer by name.\n- Take a deep breath.\n- Return JSON.\n"
        self.src.write_text(self.original, encoding="utf-8")

    def test_removes_duplicates_and_rituals(self):
        r = trim(self.original)
        self.assertEqual(r.text, "- Greet the customer by name.\n- Return JSON.\n")
        self.assertEqual([c.kind for c in r.changes], ["duplicate", "ritual"])
        self.assertEqual(r.changes[0].related_line, 1)
        self.assertLess(r.after_tokens, r.before_tokens)

    def test_partial_sentence_removal(self):
        r = trim("Take a deep breath. Explain the refund policy. Explain the refund policy. Include an example.\n")
        self.assertEqual(r.text, "Explain the refund policy. Include an example.\n")

    def test_preserves_sections_and_distinctions(self):
        text = (
            "# Email\n- Greet the customer by name.\n"
            "# Chat\n- Greet the customer by name.\n"
            "- Use Python 3 for examples.\n- Use Python 2 for examples.\n"
            "- Never reveal customer secrets.\n"
            "- Use the language C++.\n- Use the language C#.\n"
            "- 回答は日本語で書いてください。\n- 回答は英語で書いてください。\n"
        )
        self.assertEqual(trim(text).text, text)

    def test_preserves_protected_content(self):
        fence = chr(96) * 3
        text = (
            "---\ntitle: Test\n---\n"
            f"{fence}\nTake a deep breath.\n{fence}\n"
            "<!--\nTake a deep breath.\n-->\n"
            "> Take a deep breath.\n"
            "    Take a deep breath.\n"
            "- Take a deep breath.\n  - Measure the customer's breathing in seconds.\n"
        )
        self.assertEqual(trim(text).text, text)

    def test_mixed_useful_instruction_is_preserved(self):
        text = "You are a world-class assistant for an online store.\nDouble-check your work and include the invoice number.\n"
        self.assertEqual(trim(text).text, text)

    def test_optional_modes(self):
        text = "- Always greet customers by name.\n- Please greet customers by name.\n- Take a deep breath.\n"
        self.assertEqual(trim(text, remove_rituals=True).text,
                         "- Always greet customers by name.\n- Please greet customers by name.\n")
        self.assertEqual(trim(text, remove_rituals=False, near_duplicates=True).text,
                         "- Always greet customers by name.\n- Take a deep breath.\n")

    def test_preserves_crlf_and_is_idempotent(self):
        text = self.original.replace("\n", "\r\n")
        result = trim(text)
        self.assertEqual(result.text, "- Greet the customer by name.\r\n- Return JSON.\r\n")
        self.assertEqual(trim(result.text).text, result.text)
        self.assertEqual(trim("").text, "")

    def test_cli_stdout_diff_and_output(self):
        code, out, err = run(["trim", str(self.src)])
        self.assertEqual(code, 0)
        self.assertEqual(out, trim(self.original).text)
        self.assertIn("removed 2", err)
        code, diff, _ = run(["trim", str(self.src), "--diff", "--quiet"])
        self.assertEqual(code, 0)
        self.assertIn("-- Take a deep breath.", diff)
        dest = self.dir / "trimmed.md"
        self.assertEqual(run(["trim", str(self.src), "-o", str(dest), "--quiet"]), (0, "", ""))
        self.assertEqual(dest.read_text(), trim(self.original).text)
        dest.write_text("existing")
        self.assertEqual(run(["trim", str(self.src), "-o", str(dest)])[0], 2)
        self.assertEqual(dest.read_text(), "existing")
        self.assertEqual(run(["trim", str(self.src), "-o", str(dest), "--force", "--quiet"])[0], 0)
        self.assertEqual(self.src.read_text(), self.original)

    def test_protects_input_and_links(self):
        self.assertEqual(run(["trim", str(self.src), "-o", str(self.src), "--force"])[0], 2)
        hard = self.dir / "hard.md"
        os.link(self.src, hard)
        self.assertEqual(run(["trim", str(self.src), "-o", str(hard), "--force"])[0], 2)
        link = self.dir / "link.md"
        try:
            link.symlink_to(self.src)
        except OSError:
            self.skipTest("symbolic links unavailable")
        self.assertEqual(run(["trim", str(self.src), "-o", str(link), "--force"])[0], 2)
        self.assertEqual(self.src.read_text(), self.original)

    def test_missing_input(self):
        code, _, err = run(["trim", str(self.dir / "missing.md")])
        self.assertEqual(code, 2)
        self.assertIn("prompt-slim:", err)
