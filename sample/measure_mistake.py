"""Measure how much profit the stop mistake fakes, on your own price files.

    python3 measure_mistake.py folder_of_price_files

The folder holds one CSV per symbol with the header date,open,high,low,close. Nothing to install.

Strategy: buy when a fast average crosses above a slow one, sell when it crosses back, with a fixed
stop below the entry. Signals use the close, orders fill at the next open. Each setup runs twice:
once with every stop filled at the stop price, once filled at the open when the market opened past
it. Returns per trade are added up, before fees.
"""
import csv
from pathlib import Path
from statistics import median
import sys

SPEEDS = ((5, 15), (10, 25), (20, 50))
STOPS = (1, 2, 3, 5, 8)


def load(path):
    with open(path, encoding="utf-8-sig", newline="") as fh:
        rows = sorted((r["date"], *(float(r[k]) for k in ("open", "high", "low", "close"))) for r in csv.DictReader(fh))
    return [r[1:] for r in rows]


def crossings(closes, fast, slow):
    def gap(end):
        return sum(closes[end - fast + 1 : end + 1]) / fast - sum(closes[end - slow + 1 : end + 1]) / slow

    out = [0] * len(closes)
    for i in range(slow + 1, len(closes)):
        now, before = gap(i - 1), gap(i - 2)
        out[i] = 1 if now > 0 >= before else -1 if now < 0 <= before else 0
    return out


def total_return(rows, signals, stop_pct, honest):
    total, entry = 0.0, None
    for (open_, _high, low, _close), signal in zip(rows, signals):
        if entry is not None:
            stop, exit_price = entry * (1 - stop_pct / 100), None
            if signal == -1:
                exit_price = open_
            elif low <= stop:
                exit_price = min(open_, stop) if honest else stop
            if exit_price is not None:
                total += exit_price / entry - 1
                entry = None
        elif signal == 1:
            entry = open_
            if low <= open_ * (1 - stop_pct / 100):
                total -= stop_pct / 100
                entry = None
    return total


def main():
    files = sorted(Path(sys.argv[1]).glob("*.csv"))
    results = {s: [] for s in STOPS}
    used = 0
    for path in files:
        rows = load(path)
        if len(rows) < 750:
            continue
        used += 1
        for fast, slow in SPEEDS:
            signals = crossings([r[3] for r in rows], fast, slow)
            for stop in STOPS:
                results[stop].append((total_return(rows, signals, stop, False), total_return(rows, signals, stop, True)))
    print(f"{used} symbols, {sum(map(len, results.values()))} runs")
    everything = []
    for stop, pairs in results.items():
        fake = [(a - b) / a * 100 for a, b in pairs if a > 0]
        flipped = sum(a > 0 >= b for a, b in pairs)
        everything += fake
        if fake:
            print(f"stop {stop}%: {len(fake)} profitable runs, median fake share {median(fake):.1f}%, 10% or more in {sum(f >= 10 for f in fake)}, really a loss in {flipped}")
    if everything:
        print(f"all: {len(everything)} profitable runs, median {median(everything):.1f}%, 10% or more in {sum(f >= 10 for f in everything)}")


if __name__ == "__main__":
    main()
