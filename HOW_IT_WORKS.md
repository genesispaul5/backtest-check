# How each check works

## Start here: check your script (free)
`python3 check_backtest.py my_backtest.py` reads your code without running it. No trade list or price file needed. It points at the line that exits at the stop price without looking at the open, and at common ways of using future rows. It also reads notebooks and Pine scripts.

**It tells you whether the paid corrector can fix your script, before you pay:** YES, PARTLY or NO, with a reason for every line it would leave to you. The corrector uses the same code to decide, so the answers match. If your script never mentions the open price the corrected copy needs, it tells you to check your data first.

It recognises common ways of writing these mistakes, so it can miss some and can be wrong. In a sample of public scripts it had not seen at the time, we read every stop it flagged, 45 of them, and all 45 did fill at the stop.

## Then see it on your own result (free)
`python3 prove_backtest.py my_backtest.py` runs your script with and without the corrections and lists every sale that changes: the date when it can find one, the open, the price your script used and the corrected price. Put your script's own arguments after its name. `sample/proof_run_output.txt` shows one, made with `sample/made_up_prices.csv`, which is invented data.

**This step runs your script three times on your computer**: original, corrected, original again. Use it on backtests only. It stops if the script mentions placing orders, but it cannot see every way a script could do that. If your script gives random results, it says so. If nothing changes, it tells you not to buy.

**If the corrector would leave some exits to you**, their sales are listed separately, uncorrected. Where it can tell the open, it shows the days the market opened past the price your script used. For a stop that moves with the same day's prices, that is a reason to look, not proof of a mistake.

The checks below then use your trade list and prices to show how much it changed your result.

Everything here is plain Python you can read in `check_trades.py`.

## 1. Fills outside the day's price range (free)
A trade is flagged when its entry or exit price is below that day's low or above that day's high, with 0.05% leeway for rounding. Common causes: split-adjusted prices mixed with unadjusted ones, or a wrong date.

## 2. Stops that ignored a gap or an earlier hit (free)
For a long trade with a stop at S:
- If a later day **opens** below S, the best honest exit is that open. A log that shows a better exit is flagged.
- If a later day's **low** reaches S and the trade stays open past that day, it is flagged.
- If the stop is touched on the exit day but the exit was better, the result is **unclear**. Daily prices cannot show which came first, so it is never counted as a pass or as a mistake.

Short trades are the mirror image.

**Example.** Stop 95.00. The stock closes at 100 and opens the next day at 85. Nobody could sell at 95. A backtest that records 95 shows a loss of 5 when the real loss was 15.

**If your export has no stop prices**, enter one fixed stop, such as `--stop-pct 5`. A trade is flagged only when it left at exactly that price on a day that opened past it. If your trades do not behave like the stop you entered, the check says so. Trailing, ATR and moving stops need a `stop_price` column in your file.

## 3. Exits dated before the entry (free)

## Your corrected profit (free)
Your total profit, recalculated with honest stop exits. Prices outside the day's range are flagged but not corrected, because the true price is unknown.

## Only in the full report
- **Every affected trade**, with its corrected result.
- **Enough trades?** The lower end of the 95% Wilson interval for your win rate must beat the win rate you need to break even.
- **Fees and slippage** at 1x, 2x and 3x.
- **Many variants tried?** The Deflated Sharpe ratio, given how many versions you tested.
- A drawdown range from 1,000 reshuffles of your trades, and a report you can save or print.

## How much does the stop mistake matter?
We ran a simple moving-average strategy on daily prices for 47 large US stocks and ETFs, with three speed settings and five stop sizes: 705 runs, before fees. Of the 621 that showed a profit:

| fixed stop | share of the reported profit that was fake (median) | runs where 10% or more was fake |
| --- | ---: | ---: |
| 1% | 9.2% | 50 of 107 |
| 2% | 9.1% | 56 of 120 |
| 3% | 6.0% | 45 of 130 |
| 5% | 3.1% | 22 of 133 |
| 8% | 0.3% | 10 of 131 |

It turned 16 of the 621 from a loss into a reported profit. So it matters most with tight stops, and often matters little with wide ones. These are our own simulations, not customers' results, and yours will differ. `sample/measure_mistake.py` repeats the test on any price files you have.

**How common is it?** We ran the script check on 188 public Python backtests found by searching GitHub on 27 December 2026. In 62 it could judge how a stop was filled. 45 of those, about 7 in 10, filled at the stop price without handling a gap; 17 handled it. This is a search sample, not all traders, and it does not show how much each result changed. Scripts using short intraday bars or markets open around the clock may be barely affected.

The Backtesting.py and Backtrader files we generated had no such errors, because those tools filled gaps at the open.

## What this cannot find
Using information from the future while still filling at a price inside the day's range, overfitting, or bad price data. Finding nothing does not prove a backtest is right.

## Does the paid corrector give the right answer?
Check it yourself with the files in `sample/`. `example_backtest.py` is a small hand-written backtest with the mistake, and `example_backtest_fixed.py` is what the corrector made from it, unedited. `compare_with_backtesting_py.py` runs both against Backtesting.py on your price files.

We ran it on daily prices for 47 US stocks and ETFs with stops of 1, 2, 3 and 5%. Of 4,534 trades, the original disagreed with Backtesting.py on 541. The corrected copy disagreed on none. This is one strategy of our own, not proof for every script.

**What it can and cannot fix.** On the 45 public scripts above it corrects every flagged stop exit in 26, some in 8 and none in 11. In 8 of those 34 the script never mentions the open price it needs, so the owner must check their data first. We tested all 49 corrected exits on made-up price bars, evaluating only the exit's arithmetic. We did not run the scripts themselves. Every exit filled at the open after a gap and stayed the same without one. We have since improved the corrector using this sample, so we then ran it once, unchanged, on 293 readable scripts from public projects it had never seen. It flagged 95: it corrects every flagged stop exit in 65, some in 5 and none in 25. In 34 of them the script never mentions the open price. 131 of the 133 stop cases tested on made-up bars passed; two could not be tested. We did not read those 95 by hand.

It leaves an exit alone when it cannot be sure, most often because it cannot tell where the script keeps the open. It also leaves trailing stops that move with the same bar's high before being tested: that stop was not there yet at the open, so `min(open, stop)` would make the result look worse than it was. To fix one, test the old stop first, then move it.
