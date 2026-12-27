# Backtest Check

**Does your Python backtest sell at prices nobody could get?** Find out free, on your own script and your own prices.

The mistake: a stock closes at 100 and opens the next day at 85. Your stop was 95. Nobody could sell at 95, but many backtests record exactly that, so the loss looks like 5 instead of 15.

[Why this happens and how to fix it yourself](https://genesispaul5.github.io/backtest-check/stop-loss-gap.html)

## Use it

You need Python 3.11 or newer. There is nothing to install. **[Download the zip](https://github.com/genesispaul5/backtest-check/releases/latest/download/backtest-check-free.zip)**, unzip it and open a terminal in that folder. On Windows, type `py` instead of `python3`.

**New to the terminal?** Follow the [step-by-step guide](https://genesispaul5.github.io/backtest-check/how-to.html) for Windows and Mac. It's also in the zip as `HOW_TO.html`.

**1. Check your script.** This reads the code without running it.

```bash
python3 check_backtest.py my_backtest.py
```

It points at the line and tells you how to fix it. It also says YES, PARTLY or NO: can the paid corrector change this script for you?

**2. See what it does to your result.** This runs your script three times on your computer, so use it on backtests only, never on a script that can place real orders.

```bash
python3 prove_backtest.py my_backtest.py
```

It lists every sale that changes, with the open, the price your script used and the corrected price. If the paid corrector would leave some lines to you, it lists the sales from those lines separately. If nothing changes, it tells you not to buy.

Try it on the included example, which uses invented prices:

```bash
python3 prove_backtest.py sample/example_backtest.py sample/made_up_prices.csv 2
```

## Then fix it, one of two ways

- **By hand, free.** Long: `min(open, stop)`. Short: `max(open, stop)`. The check shows you where.
- **Have it done, $29 once.** The [paid package](https://genesispaul.gumroad.com/l/backtest-fix) writes a corrected copy of your `.py` script or notebook and shows every change. It also includes a fuller [report on your trade list](sample/full_report_with_mistake.html). [30-day refund, any reason](REFUNDS.md).

## What it can't do

- **It can't fix every script.** On 95 public scripts it had never seen, all with stops it flagged, it could correct every flagged exit in 65, some in 5 and none in 25. You find out which before paying.
- **It can miss mistakes.** It recognises common ways of writing a stop. Finding nothing doesn't prove a backtest is right.
- **It often matters little** with wide stops, short intraday bars or markets that trade around the clock. It matters most with daily stock bars and tight stops.
- **It doesn't correct Pine scripts.** The check reads them, but the corrector doesn't change them.

It is new and has no reviews yet. How each check works, and how we tested it: [HOW_IT_WORKS.md](HOW_IT_WORKS.md). Have only a trade list? See [GET_A_PRICE_FILE.md](GET_A_PRICE_FILE.md) and `check_trades.py`.

Our tools send nothing anywhere. If your own script downloads data, it still will. Please don't post private strategy code in [issues](https://github.com/genesispaul5/backtest-check/issues); a few lines around the stop are enough.

Free to use for your own backtests, not open source: see [LICENSE](LICENSE). Research tooling, not financial advice.
