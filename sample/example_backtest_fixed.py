"""A small hand-written backtest with a common mistake in it. Usage: python3 example_backtest.py prices.csv 2

Buys when the 20-day average crosses above the 50-day, with a fixed stop. Prices: date,open,high,low,close
"""
import csv
import sys


def run(bars, stop_pct, fast=20, slow=50):
    trades, position, order = [], None, None
    closes = [b["close"] for b in bars]
    for i, bar in enumerate(bars):
        if order == "buy":
            position = {"entry": bar["open"], "entry_date": bar["date"], "stop": closes[i - 1] * (1 - stop_pct / 100)}
        exit_price = None
        if position:
            if order == "sell":
                exit_price = bar["open"]
            elif bar["low"] <= position["stop"]:
                exit_price = min(bar['open'], position['stop'])
        if exit_price is not None:
            trades.append((position["entry_date"], bar["date"], position["entry"], exit_price))
            position = None
        order = None
        if i >= slow:
            now = sum(closes[i - fast + 1 : i + 1]) / fast - sum(closes[i - slow + 1 : i + 1]) / slow
            before = sum(closes[i - fast : i]) / fast - sum(closes[i - slow : i]) / slow
            if now > 0 >= before and not position:
                order = "buy"
            elif now < 0 <= before and position:
                order = "sell"
    return trades


if __name__ == "__main__":
    with open(sys.argv[1], newline="") as fh:
        bars = [{k: (v if k == "date" else float(v)) for k, v in row.items() if k in ("date", "open", "high", "low", "close")} for row in csv.DictReader(fh)]
    trades = run(bars, float(sys.argv[2]))
    total = sum((x / e - 1) * 100 for _, _, e, x in trades)
    print(f"{len(trades)} trades, returns added up: {total:.1f}%")
