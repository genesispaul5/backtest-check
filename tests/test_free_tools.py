"""Runs the free tools the way a user does. python3 -m unittest discover tests"""
import html
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent.parent
SAMPLE = ROOT / "sample"


def run(*args, cwd=ROOT):
    p = subprocess.run([sys.executable, *map(str, args)], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    return p.returncode, p.stdout + p.stderr


class FreeTools(unittest.TestCase):
    def test_check_finds_the_line(self):
        _, out = run("check_backtest.py", "sample/example_backtest.py")
        self.assertIn('Line 20: exit_price = position["stop"]', out)
        self.assertIn("YES. It can change all 1", out)

    def test_check_accepts_the_corrected_copy(self):
        _, out = run("check_backtest.py", "sample/example_backtest_fixed.py")
        self.assertNotIn("This exits at the stop price whenever", out)

    def test_proof_run_matches_the_published_output(self):
        code, out = run("prove_backtest.py", "sample/example_backtest.py", "sample/made_up_prices.csv", "2")
        self.assertEqual(code, 0, out)
        self.assertEqual(out.split(), (SAMPLE / "proof_run_output.txt").read_text(encoding="utf-8").split())

    def test_folder_with_spaces_accents_and_windows_line_endings(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "my b\u00e4cktests"
            folder.mkdir()
            text = "# caf\u00e9\n" + (SAMPLE / "example_backtest.py").read_text(encoding="utf-8")
            (folder / "bt.py").write_bytes(b"\xef\xbb\xbf" + text.replace("\n", "\r\n").encode("utf-8"))
            code, out = run(ROOT / "prove_backtest.py", "bt.py", SAMPLE / "made_up_prices.csv", "2", cwd=folder)
        self.assertEqual(code, 0, out)
        self.assertIn("Sold at a different price than your script used: 3.", out)

    def test_every_command_and_output_in_the_guides_is_real(self):
        for guide in ("HOW_TO.html", "docs/how-to.html"):
            text = (ROOT / guide).read_text(encoding="utf-8")
            commands = re.findall(r'data-cmd="([^"]*)"', text)
            self.assertEqual(len(commands), 3)
            seen = " ".join(" ".join(run(*html.unescape(c).split())[1].split()) for c in commands)
            for block in re.findall(r"data-out>(.*?)</pre>", text, re.S):
                self.assertIn(" ".join(html.unescape(block).split()), seen)


if __name__ == "__main__":
    unittest.main()
