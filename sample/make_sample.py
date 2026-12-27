"""Recreate the sample: one simple strategy, backtested twice on Google's daily prices, 2004 to 2013.

    pip install backtesting
    python make_sample.py

Rules: buy when the 10-day average crosses above the 25-day average, sell when it crosses back,
with a stop 2% below the entry price. Signals use the close; orders fill at the next open.

The only difference between the two runs is one line: what happens when the market opens below the
stop. The simple loop below was written by us to contain that mistake. It is not a customer's file.
"""
import csv

from backtesting.test import GOOG

GOOG.to_csv("bars.csv", index_label="date")
rows = [(d.strftime("%Y-%m-%d"), *map(float, r)) for d, r in zip(GOOG.index, GOOG[["Open", "High", "Low", "Close"]].values)]
closes = [r[4] for r in rows]


def average(end, n):
    return sum(closes[end - n + 1 : end + 1]) / n


def run(gap_aware):
    trades, entry = [], None
    for i in range(26, len(rows)):
        day, open_, _high, low, _close = rows[i]
        now, before = average(i - 1, 10) - average(i - 1, 25), average(i - 2, 10) - average(i - 2, 25)
        if entry:
            stop = round(entry[1] * 0.98, 2)
            exit_price = None
            if now < 0 <= before:
                exit_price = open_
            elif low <= stop:
                exit_price = min(open_, stop) if gap_aware else stop  # <- the one line that differs
            if exit_price is not None:
                trades.append(["GOOG", entry[0], day, entry[1], exit_price, stop, 10])
                entry = None
        elif now > 0 >= before:
            entry = (day, open_)
            if low <= round(open_ * 0.98, 2):  # stopped on the entry day
                trades.append(["GOOG", day, day, open_, round(open_ * 0.98, 2), round(open_ * 0.98, 2), 10])
                entry = None
    return trades


for name, gap_aware in (("trades_with_mistake.csv", False), ("trades_correct.csv", True)):
    result = run(gap_aware)
    with open(name, "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["symbol", "entry_date", "exit_date", "entry_price", "exit_price", "stop_price", "qty"])
        w.writerows(result)
    print(name, len(result), "trades, profit", round(sum((t[4] - t[3]) * t[6] for t in result), 2))
