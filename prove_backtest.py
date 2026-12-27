#!/usr/bin/env python3
"""Backtest Check proof run: shows what the corrections do to YOUR result, on YOUR prices, before you pay.

    python3 prove_backtest.py my_backtest.py                     (or .ipynb)
    python3 prove_backtest.py my_backtest.py prices.csv 2        anything after the name is passed to your script

This RUNS your script three times on this computer: as it is, with the corrections, then as it is again. So use it
on a backtest, never on a script that can place real orders. The last run is the original, so files your script
writes should end up as your own version leaves them. It lists every sale that changed, with the open and the stop,
so you can look up those days in your own price data. It also lists sales from exits the corrector leaves to you. Your script file is not changed and this tool sends nothing.
Needs check_backtest.py next to it. Copyright (c) 2026 Apsis Quant. Not financial advice.
"""

from __future__ import annotations

import ast
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

try:
    from . import check_backtest as check
except ImportError:
    import check_backtest as check

LIVE_ORDERS = re.compile(r"\b(submit_order|create_order|create_market_\w*order|placeOrder|place_order|order_send|futures_create_order)\s*\(")

# Runs in a separate Python, with the script's own folder first on the path, like a normal run.
CHILD = r'''
import builtins, json, sys
code_file, log_file, script = sys.argv[1:4]
sys.argv = [script] + sys.argv[4:]
sys.path[0] = __import__("os").path.dirname(script)
def _when(frame):
    names = ("date", "datetime", "timestamp", "time", "day", "dt", "ts", "Date", "Datetime", "Timestamp")
    spots = [frame.f_locals]
    for v in list(frame.f_locals.values()):
        if isinstance(v, dict) or type(v).__name__ == "Series":
            spots.append(v)
    for s in spots:
        for n in names:
            try:
                v = s[n]
            except Exception:
                continue
            if isinstance(v, (str, int)) or hasattr(v, "year"):
                return str(v)[:19]
    for s in spots[1:]:
        if hasattr(getattr(s, "name", None), "year"):
            return str(s.name)[:19]
    return ""
def _checked_fill(line, long, open_, stop):
    fill = min(open_, stop) if long else max(open_, stop)
    try:
        row = [line, _when(sys._getframe(1)), float(open_), float(stop), float(fill)]
    except Exception:
        row = [line, "", str(open_), str(stop), str(fill)]
    with open(log_file, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return fill
def _checked_left(line, price, open_, long):
    # an exit the corrector leaves alone: note the price it used and hand it back unchanged
    try:
        o = float(open_()) if open_ else None
    except Exception:
        o = None
    try:
        row = ["left", line, _when(sys._getframe(1)), o, float(price), long]
    except Exception:
        row = ["left", line, "", None, None, long]
    with open(log_file, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")
    return price
builtins._checked_fill = _checked_fill
builtins._checked_left = _checked_left
with open(code_file, encoding="utf-8") as fh:
    code = compile(fh.read(), script, "exec")
main = sys.modules["__main__"]
main.__file__ = script
exec(code, main.__dict__)
'''


def _logged(line: int, text: str) -> str:
    """The planned change, written so that it also records the open, the stop and the price used."""
    def one(call: ast.expr) -> str:
        return f"_checked_fill({line}, {call.func.id == 'min'}, {ast.unparse(call.args[0])}, {ast.unparse(call.args[1])})"
    e = ast.parse(text, mode="eval").body
    return f"({one(e.body)} if {ast.unparse(e.test)} else {one(e.orelse)})" if isinstance(e, ast.IfExp) else one(e)


def _run(source: str, path: Path, args: list[str], folder: Path, name: str) -> tuple[int, str, str, list[list]]:
    code, log = folder / f"{name}.txt", folder / f"{name}.log"
    code.write_text(source, encoding="utf-8")
    env = {**os.environ, "MPLBACKEND": "Agg", "PYTHONDONTWRITEBYTECODE": "1", "PYTHONIOENCODING": "utf-8"}
    p = subprocess.run([sys.executable, "-c", CHILD, str(code), str(log), str(path.resolve()), *args],
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env)
    rows = [json.loads(x) for x in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []
    return p.returncode, p.stdout, p.stderr, rows


def _sales(rows: list[list]) -> list[list]:
    """One row per sale: a script may use the exit price several times in a row for the same sale."""
    out: list[list] = []
    for r in rows:
        if not out or r[1:] != out[-1][1:]:
            out.append(r)
    return out


def _show_left(plan: check.FixPlan, rows: list[list]) -> None:
    """Sales made at exits the corrector does not change, so the owner can look at them."""
    rows = [r[1:] for r in _sales(rows)]
    print(f"\n{len(plan.by_hand)} more stop exit(s) in this script were left alone, so the corrected result is still incomplete:")
    unlisted = {line for line, _ in plan.by_hand} - {v[0] for v in plan.left.values()} | {r[0] for r in rows if r[3] is None}
    for line, why in plan.by_hand:
        mine = [r for r in rows if r[0] == line]
        print(f"\nLine {line}: {why}.")
        if line in unlisted:
            print("  Its sales could not be listed. The check shows the line to look at.")
            continue
        if not mine:
            print("  No sale was made here on this data.")
            continue
        known = [r for r in mine if r[2] is not None and r[4] is not None]
        look = [r for r in mine if r not in known or (r[2] < r[3] if r[4] else r[2] > r[3])]
        print(f"  Sales made here: {len(mine)}, not corrected. " + (
            f"The market opened past the price your script used on {len(look)} of them." if len(known) == len(mine)
            else "Compare your price with that day's open."))
        if look:
            print(f"  {'date':<19}  {'open':>12}  {'your price':>12}")
            for _, when, o, price, _ in look[:10]:
                print(f"  {when or '-':<19}  {'unknown' if o is None else format(o, '.4f'):>12}  {price:>12.4f}")
            if len(look) > 10:
                print(f"  ... and {len(look) - 10} more")
        if line in plan.moving:
            print("  This stop may move with the same day's prices, so these are sales to look at, not proven mistakes.")


def main(argv: list[str] | None = None) -> int:
    check.safe_output()
    argv = list(sys.argv[1:] if argv is None else argv)
    sure = "--really-run" in argv[:1]
    argv = argv[1:] if sure else argv
    if not argv or argv[0] in {"-h", "--help"}:
        print(__doc__)
        return 2
    path, args = Path(argv[0]), argv[1:]
    try:
        source = check._read(path)
        plan = check.plan_fixes(source) if path.suffix.lower() in {".py", ".ipynb"} else check.FixPlan()
    except (OSError, SyntaxError, ValueError, RecursionError) as exc:
        print(f"Could not read this file: {exc}")
        return 2
    if not plan.edits:
        print("There is nothing here the corrector can change, so do not buy it for this script. Run check_backtest.py for the details.")
        return 1
    if LIVE_ORDERS.search(source) and not sure:
        print("This script mentions placing orders, so it was NOT run. If it is only a backtest and cannot reach a real account:\n"
              f"    python3 prove_backtest.py --really-run {path.name}")
        return 2
    edits = {k: _logged(k[0], v) for k, v in plan.edits.items()}
    for k, (line, price, open_, long) in plan.left.items():
        edits[k] = f"_checked_left({line}, {price}, {f'lambda: {open_}' if open_ else None}, {long})"
    changed = check.apply_edits(source, edits)
    print(f"\nBacktest Check proof run: {path.name}\n" + "-" * 60)
    print("Running your script three times on this computer: as it is, corrected, as it is again...", flush=True)
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        runs = []
        for name, text in (("before", source), ("after", changed), ("again", source)):
            runs.append(_run(text, path, args, folder, name))
            code, _, err, _ = runs[-1]
            if code:
                last = "\n".join(err.strip().splitlines()[-4:])
                print(f"\nYour script stopped with an error in the {'corrected' if name == 'after' else 'original'} run, so there is no result:\n{last}")
                if name == "after":
                    print("Do not buy: the corrected version does not run on your data. If the error names the open price, your data may not have it.")
                else:
                    print("Use the same Python and the same arguments you normally run it with.")
                return 2
    (_, before, _, _), (_, after, _, rows), (_, again, _, _) = runs
    left = [r for r in rows if r[0] == "left"]
    sales = _sales([r for r in rows if r[0] != "left"])
    moved = [r for r in sales if r[3] != r[4]]
    print(f"\nStop exits reached in the corrected run: {len(sales)}. Sold at a different price than your script used: {len(moved)}.\n")
    if moved:
        print(f"{'line':>5}  {'date':<19}  {'open':>12}  {'your price':>12}  {'corrected':>12}")
        for line, when, o, stop, fill in moved[:20]:
            print(f"{line:>5}  {when or '-':<19}  " + "  ".join(f"{x:>12.4f}" if isinstance(x, float) else f"{x[:12]:>12}" for x in (o, stop, fill)))
        if len(moved) > 20:
            print(f"  ... and {len(moved) - 20} more")
        print("\nCheck a few: on each date the market opened past your stop, so the open was the first price you could get.")
    if before != again:
        print("\nYour script prints something different each time even without changes, so do not compare the printed results below.")
    a, b = before.splitlines(), after.splitlines()
    if len(a) == len(b):
        diff = [(x, y) for x, y in zip(a, b) if x != y]
        if diff:
            print("\nWhat your script printed:")
            for x, y in diff[:15]:
                print(f"  before     {x.strip()[:150]}\n  corrected  {y.strip()[:150]}")
        else:
            print("\nYour script printed the same thing both times." if a else "\nYour script printed nothing to compare.")
    else:
        print("\nLast lines your script printed:")
        for label, lines in (("before", a), ("corrected", b)):
            for x in lines[-6:]:
                print(f"  {label:<9}  {x.strip()[:150]}")
    if plan.by_hand:
        _show_left(plan, left)
    if not moved:
        print("\nThe correction changes no sale on this data, so do not buy it for this script.")
        return 1
    print("\nThis run saved no corrected file. The paid step writes it, with these same changes. You can also make them by hand:\n"
          "long: min(open, stop), short: max(open, stop).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
