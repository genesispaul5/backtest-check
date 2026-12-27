#!/usr/bin/env python3
"""Apsis Quant Free Check: does your backtest contain trades that could not have happened?

Runs on your own computer with Python 3.11 or newer. Nothing to install, nothing is uploaded, and
every line is here to read.

    python3 apsis_free_check.py trades.csv bars.csv
    python3 apsis_free_check.py trades.csv bars.csv --symbol SPY --stop-pct 5

trades.csv  your trade list from TradingView, Backtesting.py, Backtrader, QuantConnect or pandas
bars.csv    daily prices: date,open,high,low,close (add a symbol column if you trade several)

It counts three problems, shows the first example of each, and recalculates your profit with honest stop exits:
  1. fills outside that day's high-low range
  2. stop-losses that ignored an overnight gap or an earlier hit
  3. exits dated before their entry

Finding nothing does not prove a backtest is right. Not financial advice.
Copyright (c) 2026 Apsis Quant. Free to run and change for your own backtests; please do not resell it.
"""

from __future__ import annotations

import argparse
import csv
from dataclasses import dataclass
from datetime import date as _date, datetime, datetime as _datetime, timedelta as _timedelta
import io
import math
from pathlib import Path
import re
import sys
from typing import Any, Sequence


@dataclass(frozen=True)
class Bar:
    """Single OHLCV price bar aligned strictly on completed bar close."""

    date: str
    open: float
    high: float
    low: float
    close: float
    volume: float = 0.0
    symbol: str = "SYNTH"


@dataclass(frozen=True)
class TradeRecord:
    """Normalized trade row exported from any external backtest framework."""

    trade_no: int
    symbol: str
    entry_date: str
    exit_date: str
    entry_price: float
    exit_price: float
    qty: float = 1.0
    side: str = "LONG"
    stop_price: float | None = None
    reported_fees: float = 0.0


def _norm_key(col: str) -> str:
    """Normalize header names across TradingView, Backtesting.py, QuantConnect, Backtrader & pandas."""
    cleaned = re.sub(r"[^a-z0-9]+", "", str(col).strip().lower())
    return cleaned


def _pick(row: dict[str, str], keys: tuple[str, ...]) -> str:
    for k in keys:
        if k in row and row[k] is not None and str(row[k]).strip() != "":
            return str(row[k]).strip()
    return ""


def _parse_float(raw: str, default: float = 0.0, *, field: str = "value") -> float:
    if not raw:
        return default
    cleaned = str(raw).strip().replace("$", "").replace("%", "").replace(" ", "")
    if not cleaned:
        return default
    # Handle European decimal-comma formats like "1.234,50" or "123,45" cleanly
    if "," in cleaned and "." in cleaned:
        if re.match(r"^[+-]?\d{1,3}(?:\.\d{3})+,\d+$", cleaned):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        elif re.match(r"^[+-]?\d{1,3}(?:,\d{3})+\.\d+$", cleaned):
            cleaned = cleaned.replace(",", "")
        else:
            raise ValueError(f"Ambiguous or malformed number for {field}: '{raw}'")
    elif "," in cleaned:
        if re.match(r"^[+-]?\d{1,3}(?:,\d{3})+$", cleaned):
            cleaned = cleaned.replace(",", "")
        elif re.match(r"^[+-]?\d+,\d+$", cleaned):
            cleaned = cleaned.replace(",", ".")
        else:
            raise ValueError(f"Malformed number for {field}: '{raw}'")
    val = float(cleaned)
    if not math.isfinite(val):
        raise ValueError(f"Invalid non-finite {field}: '{raw}' (NaN/Inf not allowed)")
    return val


def _detect_slash_dayfirst(raw_dates: Sequence[str], dayfirst: bool | None = None) -> bool:
    """Detect DD/MM/YYYY vs MM/DD/YYYY once per file instead of guessing row-by-row."""
    if dayfirst is not None:
        return bool(dayfirst)
    saw_a_gt_12 = False
    saw_b_gt_12 = False
    for raw in raw_dates:
        m = re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})(?:$|[ T])", str(raw).strip())
        if not m:
            continue
        a, b = int(m.group(1)), int(m.group(2))
        if a > 12 and b <= 12:
            saw_a_gt_12 = True
        elif b > 12 and a <= 12:
            saw_b_gt_12 = True
    if saw_a_gt_12 and saw_b_gt_12:
        raise ValueError("Mixed DD/MM/YYYY and MM/DD/YYYY date formats detected in the same CSV file.")
    return saw_a_gt_12


def _parse_date(raw: str, *, field: str = "date", dayfirst: bool = False) -> str:
    txt = str(raw).strip()
    if not txt:
        raise ValueError(f"Empty {field}")
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:$|[ T])", txt)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            return _date(y, mo, d).isoformat()
        except ValueError as exc:
            raise ValueError(f"Invalid calendar {field} '{txt}': {exc}") from exc
    m_yslash = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})(?:$|[ T])", txt)
    if m_yslash:
        y, mo, d = int(m_yslash.group(1)), int(m_yslash.group(2)), int(m_yslash.group(3))
        try:
            return _date(y, mo, d).isoformat()
        except ValueError as exc:
            raise ValueError(f"Invalid calendar {field} '{txt}': {exc}") from exc
    m_slash = re.match(r"^(\d{1,2})[/-](\d{1,2})[/-](\d{4})(?:$|[ T])", txt)
    if m_slash:
        a, b, y = int(m_slash.group(1)), int(m_slash.group(2)), int(m_slash.group(3))
        mo, d = (b, a) if dayfirst else (a, b)
        try:
            return _date(y, mo, d).isoformat()
        except ValueError as exc:
            raise ValueError(f"Invalid calendar {field} '{txt}': {exc}") from exc
    raise ValueError(
        f"Unrecognized {field} '{txt}' (expected YYYY-MM-DD, YYYY/MM/DD, MM/DD/YYYY, or DD/MM/YYYY)"
    )


def _nth_weekday(year: int, month: int, weekday: int, n: int) -> _date:
    first = _date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + _timedelta(days=offset + 7 * (n - 1))


def _last_weekday(year: int, month: int, weekday: int) -> _date:
    nxt = _date(year + (1 if month == 12 else 0), 1 if month == 12 else month + 1, 1)
    last = nxt - _timedelta(days=1)
    offset = (last.weekday() - weekday) % 7
    return last - _timedelta(days=offset)


def _observed(d: _date) -> _date:
    if d.weekday() == 5:
        return d - _timedelta(days=1)
    if d.weekday() == 6:
        return d + _timedelta(days=1)
    return d


# One-off full-day NYSE closures since 1985 that no holiday rule can predict. Add new ones here.
_SPECIAL_MARKET_CLOSURES = frozenset(
    {
        _date(1985, 9, 27),   # Hurricane Gloria
        _date(1994, 4, 27),   # Day of mourning: Richard Nixon
        _date(2001, 9, 11),   # September 11 attacks (closed through September 14)
        _date(2001, 9, 12),
        _date(2001, 9, 13),
        _date(2001, 9, 14),
        _date(2004, 6, 11),   # Day of mourning: Ronald Reagan
        _date(2007, 1, 2),    # Day of mourning: Gerald Ford
        _date(2012, 10, 29),  # Hurricane Sandy
        _date(2012, 10, 30),
        _date(2018, 12, 5),   # Day of mourning: George H. W. Bush
        _date(2025, 1, 9),    # Day of mourning: Jimmy Carter
    }
)


def _us_market_holidays(year: int) -> set[_date]:
    """NYSE observed holidays plus one-off closures (used to avoid flagging holiday closures as missing bars)."""
    hols = {
        _observed(_date(year, 1, 1)),         # New Year's Day
        _nth_weekday(year, 1, 0, 3),          # MLK Day
        _nth_weekday(year, 2, 0, 3),          # Presidents' Day
        _last_weekday(year, 5, 0),            # Memorial Day
        _observed(_date(year, 7, 4)),         # Independence Day
        _nth_weekday(year, 9, 0, 1),          # Labor Day
        _nth_weekday(year, 11, 3, 4),         # Thanksgiving
        _observed(_date(year, 12, 25)),       # Christmas
    }
    if year >= 2022:
        hols.add(_observed(_date(year, 6, 19)))  # Juneteenth
    # Anonymous Gregorian Easter algorithm -> Good Friday (Easter - 2 days)
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    l = (32 + 2 * e + 2 * i - h - k) % 7
    m = (a + 11 * h + 22 * l) // 451
    month, day = divmod(h + l - 7 * m + 114, 31)
    easter = _date(year, month, day + 1)
    hols.add(easter - _timedelta(days=2))
    hols.update(d for d in _SPECIAL_MARKET_CLOSURES if d.year == year)
    return hols


def _expected_holding_weekdays(entry_iso: str, exit_iso: str) -> list[str]:
    """Expected trading weekdays (Mon-Fri excluding NYSE holidays) in (entry_date, exit_date]."""
    d0 = _date.fromisoformat(entry_iso)
    d1 = _date.fromisoformat(exit_iso)
    if d1 <= d0:
        return []
    hol_cache: dict[int, set[_date]] = {}
    out: list[str] = []
    cur = d0 + _timedelta(days=1)
    while cur <= d1:
        if cur.weekday() < 5:
            hols = hol_cache.setdefault(cur.year, _us_market_holidays(cur.year))
            if cur not in hols:
                out.append(cur.isoformat())
        cur += _timedelta(days=1)
    return out


def _is_tradingview_export(norm_headers: set[str]) -> bool:
    has_trade_num = any(k in norm_headers for k in ("trade", "tradenum", "tradenumber"))
    has_type = "type" in norm_headers
    has_dt = any(k in norm_headers for k in ("datetime", "dateandtime", "date"))
    has_price = any(k.startswith("price") for k in norm_headers)
    return has_trade_num and has_type and has_dt and has_price


def _parse_tradingview_trades(
    rows: list[dict[str, str]],
    norm_headers: list[str],
    *,
    dayfirst: bool | None = None,
    default_symbol: str | None = None,
) -> list[TradeRecord]:
    """Pair unmodified TradingView 'List of Trades' CSV rows (Entry + Exit per trade #).

    Supports both legacy (`Trade #`, `Date/Time`, `Contracts`) and current
    (`Trade number`, `Date and time`, `Position size (qty)`, `Size (qty)`) headers,
    and automatically skips unclosed/open positions (`Signal == 'Open'`).
    """
    price_keys = tuple(k for k in norm_headers if k.startswith("price"))
    extra_qty = tuple(
        k for k in norm_headers
        if k not in {"positionsizeusd", "sizeusd", "positionsizevalue"}
        and (("qty" in k and "size" in k) or ("contract" in k))
    )
    qty_keys = extra_qty + (
        "sizeqty", "positionsizeqty", "contracts", "quantity", "qty", "shares", "positionsize", "size"
    )
    dt_keys = ("datetime", "dateandtime", "date")
    sym_keys = ("symbol", "ticker", "asset")
    fee_keys = ("fees", "fee", "commission", "commissions")
    file_dayfirst = _detect_slash_dayfirst([_pick(r, dt_keys) for r in rows], dayfirst=dayfirst)

    grouped: dict[str, dict[str, dict[str, str]]] = {}
    for row in rows:
        tnum = _pick(row, ("trade", "tradenum", "tradenumber"))
        ttype = _pick(row, ("type",)).lower()
        if not tnum or not ttype:
            continue
        bucket = grouped.setdefault(tnum, {})
        if "entry" in ttype:
            bucket["entry"] = row
        elif "exit" in ttype:
            bucket["exit"] = row

    records: list[TradeRecord] = []
    ordered_keys = sorted(grouped.keys(), key=lambda s: int(s) if s.isdigit() else 999999)
    for fallback_idx, tnum in enumerate(ordered_keys, start=1):
        pair = grouped[tnum]
        en = pair.get("entry")
        ex = pair.get("exit")
        if not en or not ex:
            continue
        # Skip TradingView open/unclosed positions (Signal == "Open" or Type contains "open")
        ex_sig = _pick(ex, ("signal",)).strip().lower()
        ex_type = _pick(ex, ("type",)).strip().lower()
        if ex_sig == "open" or "open" in ex_type:
            continue
        en_dt_raw = _pick(en, dt_keys)
        ex_dt_raw = _pick(ex, dt_keys)
        if not ex_dt_raw:
            continue
        en_dt = _parse_date(en_dt_raw, field="entry_date", dayfirst=file_dayfirst)
        ex_dt = _parse_date(ex_dt_raw, field="exit_date", dayfirst=file_dayfirst)
        en_px = _parse_float(_pick(en, price_keys), field="entry_price")
        ex_px = _parse_float(_pick(ex, price_keys), field="exit_price")
        if en_px <= 0.0 or ex_px <= 0.0:
            raise ValueError(f"Trade #{tnum}: prices must be positive (got entry={en_px}, exit={ex_px})")
        qty_raw = _pick(en, qty_keys) or _pick(ex, qty_keys)
        qty = abs(_parse_float(qty_raw, 1.0, field="qty"))
        if qty <= 0.0:
            raise ValueError(f"Trade #{tnum}: quantity must be positive")
        en_type = _pick(en, ("type",)).lower()
        side = "SHORT" if "short" in en_type else "LONG"
        fallback_sym = (default_symbol or "TV").strip().upper() or "TV"
        symbol = (_pick(en, sym_keys) or _pick(ex, sym_keys) or fallback_sym).upper()
        fees = max(0.0, _parse_float(_pick(en, fee_keys), 0.0, field="fees")) + max(
            0.0, _parse_float(_pick(ex, fee_keys), 0.0, field="fees")
        )
        trade_no = int(tnum) if tnum.isdigit() else fallback_idx
        records.append(
            TradeRecord(
                trade_no=trade_no,
                symbol=symbol,
                entry_date=en_dt,
                exit_date=ex_dt,
                entry_price=en_px,
                exit_price=ex_px,
                qty=qty,
                side=side,
                stop_price=None,
                reported_fees=fees,
            )
        )
    if not records:
        raise ValueError(
            "Detected TradingView 'List of Trades' format, but found zero closed Entry/Exit trades. "
            "Check that trades are closed (open positions with Signal='Open' are skipped)."
        )
    return records


def load_trades_csv_text(
    csv_text: str,
    source_name: str = "uploaded.csv",
    *,
    dayfirst: bool | None = None,
    default_symbol: str | None = None,
) -> list[TradeRecord]:
    """Load and normalize trades CSV text from pandas, Backtrader, Backtesting.py, QuantConnect, or TradingView."""
    cleaned = csv_text.lstrip("\ufeff")
    if not cleaned.strip():
        raise ValueError(f"Trades CSV '{source_name}' is empty.")

    reader = csv.DictReader(io.StringIO(cleaned))
    if not reader.fieldnames:
        raise ValueError(f"Trades CSV '{source_name}' has no header row.")

    raw_headers = [str(h).strip() for h in reader.fieldnames if h is not None]
    norm_headers = [_norm_key(h) for h in raw_headers]
    norm_rows: list[dict[str, str]] = []
    for raw_row in reader:
        norm_rows.append(
            {_norm_key(k): (v or "").strip() for k, v in raw_row.items() if k is not None}
        )
    if not norm_rows:
        raise ValueError(f"Trades CSV '{source_name}' contains zero data rows.")

    # Auto-detect unmodified TradingView "List of Trades" export (2 rows per trade)
    if _is_tradingview_export(set(norm_headers)):
        return _parse_tradingview_trades(
            norm_rows, norm_headers, dayfirst=dayfirst, default_symbol=default_symbol
        )

    records: list[TradeRecord] = []
    entry_date_keys = ("entrydate", "entrytime", "opendate", "opentime", "datein", "entrydt")
    exit_date_keys = ("exitdate", "exittime", "closedate", "closetime", "dateout", "exitdt")
    entry_px_keys = ("entryprice", "openprice", "pricein", "entry", "avgentryprice", "buyprice")
    exit_px_keys = ("exitprice", "closeprice", "priceout", "exit", "avgexitprice", "sellprice")
    qty_keys = ("qty", "quantity", "shares", "size", "contracts", "positionsize")
    stop_keys = ("stopprice", "stop", "sl", "stoploss", "stoppx")
    side_keys = ("side", "direction", "type")
    fee_keys = ("fees", "fee", "commission", "commissions")
    sym_keys = ("symbol", "symbols", "ticker", "asset", "instrument")
    all_raw_dates = [
        d for r in norm_rows for d in (_pick(r, entry_date_keys), _pick(r, exit_date_keys)) if d
    ]
    file_dayfirst = _detect_slash_dayfirst(all_raw_dates, dayfirst=dayfirst)
    fallback_sym = (default_symbol or "TRADE").strip().upper() or "TRADE"

    for idx, row in enumerate(norm_rows, start=1):
        entry_date_raw = _pick(row, entry_date_keys)
        exit_date_raw = _pick(row, exit_date_keys)
        entry_raw = _pick(row, entry_px_keys)
        exit_raw = _pick(row, exit_px_keys)
        if not entry_date_raw or not exit_date_raw or not entry_raw or not exit_raw:
            raise ValueError(
                f"Could not map row {idx} in '{source_name}'. "
                f"Need columns equivalent to: entry_date, exit_date, entry_price, exit_price "
                f"(TradingView, Backtesting.py, QuantConnect, Backtrader & pandas headers are auto-detected). "
                f"Detected headers: [{', '.join(raw_headers)}]"
            )
        entry_px = _parse_float(entry_raw, field=f"row {idx} entry_price")
        exit_px = _parse_float(exit_raw, field=f"row {idx} exit_price")
        if entry_px <= 0.0 or exit_px <= 0.0:
            raise ValueError(f"Row {idx}: prices must be positive (got entry={entry_px}, exit={exit_px}).")

        qty_signed = _parse_float(_pick(row, qty_keys), 1.0, field=f"row {idx} qty")
        if qty_signed == 0.0:
            raise ValueError(f"Row {idx}: quantity/size cannot be zero.")
        raw_side = _pick(row, side_keys).upper()
        if "SHORT" in raw_side or raw_side in {"SELL", "S"}:
            side = "SHORT"
        elif "LONG" in raw_side or raw_side in {"BUY", "B"}:
            side = "LONG"
        else:
            # Backtesting.py exports short trades with negative Size
            side = "SHORT" if qty_signed < 0 else "LONG"

        qty = abs(qty_signed)
        stop_str = _pick(row, stop_keys)
        if not stop_str or stop_str.strip().lower() in {"nan", "none", "null", "-"}:
            stop_px = None
        else:
            stop_px = _parse_float(stop_str, field=f"row {idx} stop_price")
            if stop_px <= 0.0:
                stop_px = None
        fees = max(0.0, _parse_float(_pick(row, fee_keys), 0.0, field=f"row {idx} fees"))
        symbol = (_pick(row, sym_keys) or fallback_sym).upper()
        records.append(
            TradeRecord(
                trade_no=idx,
                symbol=symbol,
                entry_date=_parse_date(entry_date_raw, field=f"row {idx} entry_date", dayfirst=file_dayfirst),
                exit_date=_parse_date(exit_date_raw, field=f"row {idx} exit_date", dayfirst=file_dayfirst),
                entry_price=entry_px,
                exit_price=exit_px,
                qty=qty,
                side=side,
                stop_price=stop_px,
                reported_fees=fees,
            )
        )
    if not records:
        raise ValueError(f"Trades CSV '{source_name}' contains zero valid trade rows.")
    return records


MIN_RULE_PRICE_MATCHES = 3


MAX_RULE_CONFLICT_SHARE = 0.10


def validate_stop_rule(stop_pct: float | None = None, stop_points: float | None = None) -> tuple[str, float] | None:
    """Validate a user-declared fixed stop: percent of entry (5 = 5%) or price distance from entry."""
    if stop_pct is not None and stop_points is not None:
        raise ValueError("Enter the stop rule as a percentage OR a price distance, not both.")
    if stop_pct is not None:
        pct = float(stop_pct)
        if not math.isfinite(pct) or not 0.0 < pct < 100.0:
            raise ValueError(f"Stop percentage must be above 0 and below 100 (5 means 5%); got {stop_pct}.")
        return ("percent", pct)
    if stop_points is not None:
        pts = float(stop_points)
        if not math.isfinite(pts) or pts <= 0.0:
            raise ValueError(f"Stop distance must be a positive price amount; got {stop_points}.")
        return ("points", pts)
    return None


def _rule_stop_price(t: TradeRecord, rule: tuple[str, float]) -> float:
    kind, value = rule
    distance = t.entry_price * value / 100.0 if kind == "percent" else value
    stop = t.entry_price - distance if t.side == "LONG" else t.entry_price + distance
    if stop <= 0.0:
        raise ValueError(
            f"Trade #{t.trade_no}: stop distance {value:g} is not smaller than its entry price {t.entry_price:g}."
        )
    return stop


def _price_rounding(trades: Sequence[TradeRecord]) -> float:
    """Half of the smallest price step used in the log (2 to 8 decimals), to absorb rounded fills."""
    places = 2
    for t in trades:
        for px in (t.entry_price, t.exit_price):
            text = f"{px:.8f}".rstrip("0")
            places = max(places, len(text.split(".")[1]))
    return 0.5 * 10.0 ** (-places)


def _classify_rule_stop(
    t: TradeRecord, stop: float, holding_bars: Sequence[Bar], rounding: float
) -> tuple[str, float | None, str]:
    """Compare one trade with a user-declared stop without assuming that the rule is right.

    Returns (outcome, adjusted_exit, detail). Outcomes:
      GAP_FILL  exited at the rule price on a day that opened past it (the only provable violation)
      AT_STOP   exited at the rule price on a day that did not open past it
      AT_OPEN   exited at the open of a day that gapped past the rule price (honest fill)
      AMBIGUOUS rule price touched on the exit day, but the exit was better
      CONFLICT  the trade did not behave as if this stop existed
      NONE      rule price never reached
    """
    sign = 1.0 if t.side == "LONG" else -1.0
    tol = max(stop * 0.0005, rounding * 1.01)
    for b in holding_bars:
        day = b.date[:10]
        is_exit = day == t.exit_date
        eps = max(1e-4, b.close * 0.0005)
        opened_past = day > t.entry_date and sign * (b.open - stop) < 0.0
        worst = b.low if t.side == "LONG" else b.high
        if is_exit:
            at_stop = abs(t.exit_price - stop) <= tol
            if at_stop and opened_past and sign * (t.exit_price - b.open) > eps:
                return (
                    "GAP_FILL",
                    b.open,
                    f"{t.side} stop {stop:.4f} (from your stop rule) gapped open at {b.open:.4f} on {day}; "
                    f"reported exit {t.exit_price:.4f} on {t.exit_date} adjusted to {b.open:.4f}",
                )
            if at_stop:
                return ("AT_STOP", None, "")
            if opened_past and abs(t.exit_price - b.open) <= eps:
                return ("AT_OPEN", None, "")
            if sign * (t.exit_price - stop) < 0.0:
                return ("CONFLICT", None, f"#{t.trade_no} exited at {t.exit_price:g}, beyond a stop at {stop:.4g}")
            if opened_past and sign * (b.open - stop) < -tol:
                return ("CONFLICT", None, f"#{t.trade_no} opened past a stop at {stop:.4g} on {day} but exited at {t.exit_price:g}")
            if sign * (worst - stop) <= 0.0:
                return (
                    "AMBIGUOUS",
                    None,
                    f"{t.side} stop {stop:.4f} (from your stop rule) was touched on exit day {day} "
                    f"while exit was {t.exit_price:.4f}; daily bars cannot prove which came first",
                )
        elif day > t.entry_date and sign * (worst - stop) < -tol:
            return ("CONFLICT", None, f"#{t.trade_no} was still open after {day}, when the price passed a stop at {stop:.4g}")
    return ("NONE", None, "")


def _evaluate_stop_rule(
    trades: Sequence[TradeRecord],
    bars_by_sym: dict[str, list[Bar]],
    rule: tuple[str, float],
) -> tuple[dict[int, tuple[str, float | None, str]], dict[str, Any]]:
    """Apply the declared rule to trades without a stop price and measure how well it fits the log."""
    rounding = _price_rounding(trades)
    outcomes: dict[int, tuple[str, float | None, str]] = {}
    applied = 0
    for i, t in enumerate(trades):
        if t.stop_price is not None:
            continue
        applied += 1
        stop = _rule_stop_price(t, rule)
        held = [b for b in bars_by_sym.get(t.symbol.upper(), ()) if t.entry_date <= b.date[:10] <= t.exit_date]
        if held:
            outcomes[i] = _classify_rule_stop(t, stop, held, rounding)

    def count(*kinds: str) -> int:
        return sum(1 for o in outcomes.values() if o[0] in kinds)

    at_price = count("GAP_FILL", "AT_STOP")
    conflicts = count("CONFLICT")
    triggered = at_price + count("AT_OPEN") + conflicts
    if applied == 0:
        status = "NOT_NEEDED"
    elif not outcomes:
        status = "NOT_CHECKED"
    elif conflicts > MAX_RULE_CONFLICT_SHARE * triggered:
        status = "MISMATCH"
    elif at_price < MIN_RULE_PRICE_MATCHES:
        status = "UNPROVEN"
    else:
        status = "CONSISTENT"
    # A rule contradicted more often than it is matched proves nothing about any single trade.
    contradicted = conflicts > at_price
    kind, value = rule
    label = f"{value:g}% from entry" if kind == "percent" else f"{value:g} price points from entry"
    info = {
        "source": "USER_DECLARED",
        "type": kind,
        "value": value,
        "label": label,
        "status": status,
        "trades_using_rule": applied,
        "trades_with_own_stop": len(trades) - applied,
        "exits_at_rule_price": at_price,
        "exits_at_gap_open": count("AT_OPEN"),
        "conflicting_trades": conflicts,
        "conflict_examples": [o[2] for o in outcomes.values() if o[0] == "CONFLICT"][:5],
        "gap_fills_proven": 0 if contradicted else count("GAP_FILL"),
    }
    drop = {"CONFLICT", "NONE", "AT_STOP", "AT_OPEN"}
    if status != "CONSISTENT":
        drop.add("AMBIGUOUS")
    if contradicted:
        drop.add("GAP_FILL")
    return {i: o for i, o in outcomes.items() if o[0] not in drop}, info


REQUIRED_COLUMNS = ("date", "open", "high", "low", "close")


# Other names for the date column, in order of preference ("time" is TradingView, the rest pandas).
DATE_COLUMN_ALIASES = ("datetime", "date and time", "date/time", "timestamp", "time")


_UNIX_TIME = re.compile(r"^(\d{9,10}|\d{12,13})(?:\.0+)?$")


def _unix_to_iso_date(raw: str) -> str | None:
    """UTC calendar date for a UNIX time in seconds or milliseconds, or None for any other text."""
    m = _UNIX_TIME.match(str(raw).strip())
    if not m:
        return None
    digits = m.group(1)
    seconds = int(digits) // 1000 if len(digits) >= 12 else int(digits)
    return (_datetime(1970, 1, 1) + _timedelta(seconds=seconds)).date().isoformat()


def _detect_bars_dayfirst(raw_dates: list[str], dayfirst: bool | None = None) -> bool:
    """Determine DD/MM/YYYY vs MM/DD/YYYY consistently once per file."""
    if dayfirst is not None:
        return bool(dayfirst)
    saw_a_gt_12 = False
    saw_b_gt_12 = False
    for raw in raw_dates:
        m = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:$|[ T])", str(raw).strip())
        if not m:
            continue
        a, b = int(m.group(1)), int(m.group(2))
        if a > 12 and b <= 12:
            saw_a_gt_12 = True
        elif b > 12 and a <= 12:
            saw_b_gt_12 = True
    if saw_a_gt_12 and saw_b_gt_12:
        raise ValueError("Mixed DD/MM/YYYY and MM/DD/YYYY date formats detected in the same CSV file.")
    return saw_a_gt_12


def _parse_strict_date(raw: str, row_num: int, *, dayfirst: bool = False) -> str:
    txt = str(raw).strip()
    if not txt:
        raise ValueError(f"Row {row_num}: empty date")
    m_iso = re.match(r"^(\d{4})-(\d{2})-(\d{2})(?:$|[ T])", txt)
    if m_iso:
        y, mo, d = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        try:
            return _date(y, mo, d).isoformat()
        except ValueError as exc:
            raise ValueError(f"Row {row_num}: invalid calendar date '{txt}' ({exc})") from exc
    m_yslash = re.match(r"^(\d{4})/(\d{1,2})/(\d{1,2})(?:$|[ T])", txt)
    if m_yslash:
        y, mo, d = int(m_yslash.group(1)), int(m_yslash.group(2)), int(m_yslash.group(3))
        try:
            return _date(y, mo, d).isoformat()
        except ValueError as exc:
            raise ValueError(f"Row {row_num}: invalid calendar date '{txt}' ({exc})") from exc
    m_slash = re.match(r"^(\d{1,2})/(\d{1,2})/(\d{4})(?:$|[ T])", txt)
    if m_slash:
        a, b, y = int(m_slash.group(1)), int(m_slash.group(2)), int(m_slash.group(3))
        mo, d = (b, a) if dayfirst else (a, b)
        try:
            return _date(y, mo, d).isoformat()
        except ValueError as exc:
            raise ValueError(f"Row {row_num}: invalid calendar date '{txt}' ({exc})") from exc
    raise ValueError(f"Row {row_num}: unrecognized date '{txt}' (expected YYYY-MM-DD, YYYY/MM/DD, MM/DD/YYYY, or DD/MM/YYYY)")


def _flatten_yfinance_header(text: str, source_name: str) -> str:
    """Turn the three-row header of `yf.download(...).to_csv()` into one row; other files are returned unchanged."""
    lines = text.splitlines()
    if len(lines) < 4:
        return text
    head, tickers, index_row = (next(csv.reader([ln]), []) for ln in lines[:3])
    first = [r[0].strip().lower() if r else "" for r in (head, tickers, index_row)]
    if first[:2] != ["price", "ticker"] or first[2] not in ("date", "datetime"):
        return text
    names = {t.strip().upper() for t in tickers[1:] if t.strip()}
    if len(names) != 1:
        raise ValueError(
            f"OHLCV CSV '{source_name}' holds several tickers side by side ({', '.join(sorted(names)[:5])}). "
            "Save one ticker per file, or use one row per symbol per day with a symbol column."
        )
    return "\n".join([",".join(["date", *(c.strip() for c in head[1:])]), *lines[3:]]) + "\n"


def load_ohlcv_csv_text(
    csv_text: str,
    symbol: str = "CSV",
    source_name: str = "bars.csv",
    dayfirst: bool | None = None,
) -> list[Bar]:
    """Parse and validate OHLCV CSV text sorted chronologically by `(symbol, date)`.

    Required columns (case-insensitive): `date,open,high,low,close`. The date column may also be named
    `datetime`, `time` or `timestamp`, or be an unnamed first column (pandas index).
    Optional columns: `symbol` (or `ticker`/`asset`), `volume`.
    Raises ValueError on malformed headers, NaN/Inf/non-positive prices, inverted high/low,
    invalid dates, or duplicate `(symbol, date)` rows.
    """
    unix_weekdays: set[int] = set()
    cleaned = csv_text.lstrip("\ufeff")
    if not cleaned.strip():
        raise ValueError(f"OHLCV CSV '{source_name}' is empty.")

    cleaned = _flatten_yfinance_header(cleaned, source_name)
    reader = csv.DictReader(io.StringIO(cleaned))
    if reader.fieldnames is None:
        raise ValueError(f"OHLCV CSV '{source_name}' is missing a header row.")
    header_map = {col.strip().lower(): col for col in reader.fieldnames if col}
    if "date" not in header_map:
        alias = next((a for a in DATE_COLUMN_ALIASES if a in header_map), None)
        if alias is not None:
            header_map["date"] = header_map[alias]
        elif reader.fieldnames[0] is not None and not reader.fieldnames[0].strip():
            header_map["date"] = reader.fieldnames[0]  # pandas writes an unnamed index as a blank first header
    missing = [c for c in REQUIRED_COLUMNS if c not in header_map]
    if missing:
        found = ", ".join(c.strip() for c in reader.fieldnames if c)
        raise ValueError(
            f"OHLCV CSV '{source_name}' missing required column(s): {', '.join(missing)}. "
            f"Found columns: [{found}]"
            + (". The date column can be named date, datetime, time or timestamp" if "date" in missing else "")
        )

    raw_rows = list(reader)
    for r in raw_rows:
        as_iso = _unix_to_iso_date(r.get(header_map["date"]) or "")
        if as_iso is not None:
            r[header_map["date"]] = as_iso
            unix_weekdays.add(_date.fromisoformat(as_iso).weekday())
    if 6 in unix_weekdays and 4 not in unix_weekdays:
        # Sessions that open the evening before (UTC) would land on the wrong day and cause false alarms.
        raise ValueError(
            f"OHLCV CSV '{source_name}' uses UNIX times that fall on Sundays but never on Fridays, so its trading days "
            "are unclear. Export the dates as YYYY-MM-DD instead."
        )
    file_dayfirst = _detect_bars_dayfirst(
        [(r.get(header_map["date"]) or "") for r in raw_rows],
        dayfirst=dayfirst,
    )
    sym_key = header_map.get("symbol") or header_map.get("ticker") or header_map.get("asset")
    bars: list[Bar] = []
    seen_keys: set[tuple[str, str]] = set()
    for row_num, raw in enumerate(raw_rows, start=2):
        dt_key = _parse_strict_date(raw.get(header_map["date"]) or "", row_num, dayfirst=file_dayfirst)
        bar_sym = ((raw.get(sym_key) or "").strip().upper() if sym_key else "") or symbol
        dedup_key = (bar_sym, dt_key)
        if dedup_key in seen_keys:
            raise ValueError(f"Row {row_num}: duplicate (symbol, date) '{bar_sym} {dt_key}' (use daily bars: one row per symbol per day)")
        seen_keys.add(dedup_key)
        try:
            o = float(str(raw[header_map["open"]]).replace(",", "").replace("$", ""))
            h = float(str(raw[header_map["high"]]).replace(",", "").replace("$", ""))
            lo = float(str(raw[header_map["low"]]).replace(",", "").replace("$", ""))
            c = float(str(raw[header_map["close"]]).replace(",", "").replace("$", ""))
            vol_key = header_map.get("volume")
            vol_raw = (raw.get(vol_key) or "").strip() if vol_key else ""
            v = float(vol_raw.replace(",", "")) if vol_raw else 0.0
        except (TypeError, ValueError) as exc:
            raise ValueError(f"Row {row_num}: invalid numeric OHLCV value ({exc})") from exc

        if not all(math.isfinite(x) for x in (o, h, lo, c, v)):
            raise ValueError(f"Row {row_num}: OHLCV values must be finite numbers (no NaN/Inf)")
        if min(o, h, lo, c) <= 0.0:
            raise ValueError(f"Row {row_num}: OHLC prices must be positive")
        if h < max(o, c, lo) or lo > min(o, c, h):
            raise ValueError(f"Row {row_num}: inconsistent high/low bounds (h={h}, l={lo}, o={o}, c={c})")
        bars.append(Bar(date=dt_key, open=o, high=h, low=lo, close=c, volume=max(0.0, v), symbol=bar_sym))

    if len(bars) < 2:
        raise ValueError(f"OHLCV CSV '{source_name}' must contain at least 2 valid OHLCV rows.")
    bars.sort(key=lambda b: (b.symbol, b.date))
    return bars


# ---------------------------------------------------------------------------
# The three free checks
# ---------------------------------------------------------------------------


def _outside(price: float, bar: Bar) -> bool:
    eps = max(1e-4, bar.close * 0.0005)  # 0.05% leeway for rounding
    return price < bar.low - eps or price > bar.high + eps


def _stop_problem(t: TradeRecord, held: Sequence[Bar]) -> tuple[str, float]:
    """Explain how a trade ignored its own stop price and give the honest exit; the text is empty if it did not."""
    stop = t.stop_price
    if stop is None:
        return "", t.exit_price
    sign = 1.0 if t.side == "LONG" else -1.0
    for b in held:
        eps = max(1e-4, b.close * 0.0005)
        if sign * (b.open - stop) < 0.0 and (b.date < t.exit_date or sign * (t.exit_price - b.open) > eps):
            return f"stop {stop:g}, but {b.date} opened at {b.open:g}, already past it. Your log says it exited at {t.exit_price:g}.", b.open
        worst = b.low if t.side == "LONG" else b.high
        if sign * (worst - stop) <= 0.0 and b.date < t.exit_date:
            return f"stop {stop:g} was hit on {b.date}, but your log keeps the trade open until {t.exit_date}.", stop
    return "", t.exit_price


def _stop_unclear(t: TradeRecord, exit_bar: Bar | None) -> bool:
    """True when the stop was touched on the exit day but the exit was better: daily prices cannot settle it."""
    if t.stop_price is None or exit_bar is None or t.exit_date < t.entry_date:
        return False
    eps = max(1e-4, exit_bar.close * 0.0005)
    sign = 1.0 if t.side == "LONG" else -1.0
    worst = exit_bar.low if t.side == "LONG" else exit_bar.high
    return sign * (worst - t.stop_price) <= 0.0 and sign * (t.exit_price - t.stop_price) > eps


def free_check(
    trades: Sequence[TradeRecord],
    bars: Sequence[Bar],
    stop_pct: float | None = None,
    stop_points: float | None = None,
) -> dict[str, Any]:
    """Return the trade numbers behind each problem, one example of each, and what could not be checked."""
    rule = validate_stop_rule(stop_pct, stop_points)
    symbols = sorted({t.symbol.upper() for t in trades})
    unnamed = {b.symbol.upper() for b in bars} == {"CSV"}
    if unnamed and len(symbols) != 1:
        raise ValueError("Your trades cover several symbols, so the price file needs a symbol column.")
    by_symbol: dict[str, list[Bar]] = {}
    for b in bars:
        by_symbol.setdefault(symbols[0] if unnamed else b.symbol.upper(), []).append(b)
    for rows in by_symbol.values():
        rows.sort(key=lambda b: b.date)
    lookup = {(sym, b.date[:10]): b for sym, rows in by_symbol.items() for b in rows}

    outcomes, rule_info = _evaluate_stop_rule(trades, by_symbol, rule) if rule else ({}, None)
    found: dict[str, list[int]] = {"range": [], "stop": [], "dates": []}
    example: dict[str, str] = {}
    fills_checked = stops_checked = 0
    unclear: list[int] = []
    reported = corrected = 0.0

    def add(kind: str, t: TradeRecord, text: str) -> None:
        if t.trade_no not in found[kind]:
            found[kind].append(t.trade_no)
        example.setdefault(kind, f"Trade {t.trade_no} ({t.symbol.upper()}): {text}")

    for i, t in enumerate(trades):
        sym = t.symbol.upper()
        entry_bar, exit_bar = lookup.get((sym, t.entry_date)), lookup.get((sym, t.exit_date))
        fills_checked += entry_bar is not None and exit_bar is not None
        if t.exit_date < t.entry_date:
            add("dates", t, f"exits on {t.exit_date}, before it enters on {t.entry_date}.")
        if entry_bar is not None and _outside(t.entry_price, entry_bar):
            add("range", t, f"entered at {t.entry_price:g} on {t.entry_date}, when prices ran from {entry_bar.low:g} to {entry_bar.high:g}.")

        problem, honest_exit = "", t.exit_price
        if t.exit_date > t.entry_date and by_symbol.get(sym):
            held = [b for b in by_symbol[sym] if t.entry_date < b.date <= t.exit_date]
            days = {b.date[:10] for b in by_symbol[sym]}
            complete = all(d in days for d in _expected_holding_weekdays(t.entry_date, t.exit_date))
            if held and exit_bar is not None and complete and (t.stop_price is not None or rule):
                stops_checked += 1
            problem, honest_exit = _stop_problem(t, held)
        outcome = outcomes.get(i)
        if outcome is not None and outcome[0] == "GAP_FILL":
            problem, honest_exit = outcome[2] + ".", outcome[1]
        elif outcome is not None or (not problem and _stop_unclear(t, exit_bar)):
            unclear.append(t.trade_no)
        size = t.qty * (1.0 if t.side == "LONG" else -1.0)
        reported += (t.exit_price - t.entry_price) * size - t.reported_fees
        corrected += (honest_exit - t.entry_price) * size - t.reported_fees
        if problem:
            add("stop", t, problem)
        elif exit_bar is not None and _outside(t.exit_price, exit_bar):
            add("range", t, f"exited at {t.exit_price:g} on {t.exit_date}, when prices ran from {exit_bar.low:g} to {exit_bar.high:g}.")

    return {
        "trades": len(trades), "found": found, "example": example, "fills_checked": fills_checked,
        "stops_checked": stops_checked, "rule": rule_info, "unclear": unclear,
        "reported_profit": reported, "corrected_profit": corrected,
        "same_day": sum(t.entry_date == t.exit_date for t in trades),
        "impossible_trades": len({n for numbers in found.values() for n in numbers}),
    }


def _print_result(r: dict[str, Any]) -> None:
    total = r["trades"]
    print(f"\nApsis Quant Free Check: {total} trades read")
    print("-" * 60)
    rule = r["rule"]
    rule_open = rule is not None and rule["status"] not in ("CONSISTENT", "NOT_NEEDED")
    labels = (
        ("range", "Fills outside the day's price range", r["fills_checked"]),
        ("stop", "Stops that ignored a gap or an earlier hit", r["stops_checked"]),
        ("dates", "Exits dated before the entry", total),
    )
    complete = True
    for kind, label, checked in labels:
        count = len(r["found"][kind])
        note = f"checked {checked} of {total} trades"
        if checked == 0 and not count:
            note = "NOT RUN: no matching prices" if kind == "range" else "NOT RUN: no stop prices. If you used one fixed stop, add --stop-pct 5"
        elif kind == "stop" and r["same_day"]:
            note += f"; {r['same_day']} opened and closed the same day, which daily prices cannot check"
        if kind == "stop" and checked and rule_open:
            note += f"; the stop you entered did not clearly fit these trades ({rule['status'].lower()})"
        if kind == "stop" and r["unclear"]:
            complete = False
        complete = complete and checked == total and not (kind == "stop" and rule_open)
        print(f"{label}: {count}  ({note})")
        if count:
            print(f"    Example: {r['example'][kind]}")
        if kind == "stop" and r["unclear"]:
            print(f"    Unclear: {len(r['unclear'])} more touched the stop on the exit day. Daily prices cannot show which came first.")
    print("-" * 60)
    bad = r["impossible_trades"]
    if bad:
        print(f"{bad} of {total} trades could not have happened as recorded.")
        if r["found"]["stop"]:
            print(f"With honest stop exits, your profit goes from {r['reported_profit']:,.2f} to {r['corrected_profit']:,.2f}.")
    elif complete:
        print("None of these three problems were found. That does not prove the backtest is right.")
    else:
        print("INCOMPLETE: nothing found in what could be checked, but some of it could not be checked.")
    print(
        "\nThe full report lists every affected trade with its corrected result, tests your profit against higher fees\n"
        "and slippage, and checks whether you have enough trades to trust the win rate.\n"
    )


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Free check for backtest trades that could not have happened.")
    ap.add_argument("trades", help="your exported trade list (CSV)")
    ap.add_argument("bars", help="daily prices (CSV)")
    ap.add_argument("--symbol", default=None, help="symbol to use when the files do not name one")
    ap.add_argument("--stop-pct", type=float, default=None, help="fixed stop, percent from entry (5 means 5%%)")
    ap.add_argument("--stop-points", type=float, default=None, help="fixed stop, price distance from entry")
    a = ap.parse_args(argv)
    try:
        trades = load_trades_csv_text(Path(a.trades).read_text(encoding="utf-8-sig"), **({"default_symbol": a.symbol} if a.symbol else {}))
        bars = load_ohlcv_csv_text(Path(a.bars).read_text(encoding="utf-8-sig"), symbol="CSV", source_name=Path(a.bars).name)
        result = free_check(trades, bars, a.stop_pct, a.stop_points)
    except (OSError, ValueError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2
    _print_result(result)
    return 1 if result["impossible_trades"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
