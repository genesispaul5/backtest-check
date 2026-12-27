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
PARTLY = """bars = [{"date": "2024-01-02", "open": 100.0, "high": 101.0, "low": 99.0},
        {"date": "2024-01-03", "open": 85.0, "high": 88.0, "low": 84.0},
        {"date": "2024-01-04", "open": 97.0, "high": 99.0, "low": 90.0}]
def fixed_stop(stop):
    for bar in bars:
        if bar["low"] <= stop:
            exit_price = stop
            return exit_price
def trailing(bars, dist):
    stop = 0
    for bar in bars:
        stop = max(stop, bar["high"] - dist)
        if bar["low"] <= stop:
            exit_price = stop
            return exit_price
print(fixed_stop(95.0), trailing(bars, 5), trailing(bars[2:], 5), trailing([], 5))
"""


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

    def test_partly_fixable_script_lists_the_sales_left_alone(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp) / "bt.py"
            script.write_text(PARTLY, encoding="utf-8")
            _, checked = run("check_backtest.py", script)
            code, out = run("prove_backtest.py", script)
        self.assertIn("PARTLY. It can change 1 of the 2", checked)
        self.assertIn("Test the stop as it stood before this bar first", checked)
        self.assertEqual(code, 0, out)
        self.assertIn("corrected  85.0 96.0 94.0 None", out)
        self.assertIn("Sales made here: 2, not corrected.", out)


if __name__ == "__main__":
    unittest.main()
