"""Does the corrected copy match Backtesting.py trade for trade? Needs: pip install backtesting pandas

    python3 compare_with_backtesting_py.py folder_of_price_csvs example_backtest.py example_backtest_fixed.py
"""
import importlib.util
from pathlib import Path
import sys
import warnings

import pandas as pd
from backtesting import Backtest, Strategy

warnings.filterwarnings("ignore")


def load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def mean(values, n):
    return pd.Series(values).rolling(n).mean()


class Cross(Strategy):
    stop_pct = 2.0

    def init(self):
        self.fast, self.slow = self.I(mean, self.data.Close, 20), self.I(mean, self.data.Close, 50)

    def next(self):
        if len(self.data) < 51:
            return
        now, before = self.fast[-1] - self.slow[-1], self.fast[-2] - self.slow[-2]
        if now > 0 >= before and not self.position:
            self.buy(size=1, sl=self.data.Close[-1] * (1 - self.stop_pct / 100))
        elif now < 0 <= before and self.position:
            self.position.close()


def main():
    original, fixed = load(sys.argv[2], "original"), load(sys.argv[3], "fixed")
    count = {"runs": 0, "trades": 0, "original differs": 0, "corrected differs": 0}
    for path in sorted(Path(sys.argv[1]).glob("*.csv")):
        df = pd.read_csv(path, parse_dates=["date"]).set_index("date")[["open", "high", "low", "close"]]
        bars = [{"date": d.date().isoformat(), **row} for d, row in zip(df.index, df.to_dict("records"))]
        bt = Backtest(df.rename(columns=str.capitalize), Cross, cash=1e9, finalize_trades=False)
        for pct in (1.0, 2.0, 3.0, 5.0):
            t = bt.run(stop_pct=pct)._trades
            engine = [(a.date().isoformat(), b.date().isoformat(), e, x) for a, b, e, x in zip(t.EntryTime, t.ExitTime, t.EntryPrice, t.ExitPrice)]
            engine.sort()
            count["runs"] += 1
            count["trades"] += len(engine)
            for key, module in (("original differs", original), ("corrected differs", fixed)):
                mine = sorted(module.run(bars, pct))
                same = sum(a[:2] == b[:2] and abs(a[2] - b[2]) < 1e-6 and abs(a[3] - b[3]) < 1e-6 for a, b in zip(mine, engine))
                count[key] += max(len(mine), len(engine)) - same
    print(count)


if __name__ == "__main__":
    main()
