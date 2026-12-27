# Getting your price file

You need daily prices for the days your trades were open: `date,open,high,low,close`. Use **the same prices your backtest used**. Mixing split- or dividend-adjusted prices with unadjusted ones causes false alarms.

| You use | Do this |
| --- | --- |
| **Backtesting.py** | You already have it: `data.to_csv("bars.csv")`, where `data` is the DataFrame you gave to `Backtest`. |
| **pandas** | `prices.to_csv("bars.csv")` |
| **Backtrader** | If you loaded a DataFrame, save that one: `df.to_csv("bars.csv")` |
| **TradingView** | Open the same symbol on a daily chart and use its chart data export. This depends on your TradingView plan. |
| **QuantConnect** | In a research notebook, save the daily history for your symbol with `.to_csv("bars.csv")`. Its licence may limit what data you can download. |
| **yfinance** | `yf.download("SPY", start="2015-01-01", auto_adjust=False).to_csv("bars.csv")`, one ticker per file |

Several symbols? Put them in one file, one row per symbol per day, with a `symbol` column.

Tested with files we generated in Backtesting.py, Backtrader and pandas, and with exports other people have made public: 17 from TradingView and 10 of 11 from QuantConnect loaded. The one that failed held options that expired at a price of zero, which is not supported.
