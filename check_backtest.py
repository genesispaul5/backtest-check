#!/usr/bin/env python3
"""Backtest Check: does your backtest script fill trades at prices nobody could get?

Point it at your script. It reads the code, never runs it, and shows the line to look at.
Python 3.11 or newer, nothing to install, nothing is uploaded, and every line is here to read.

    python3 check_backtest.py my_backtest.py
    python3 check_backtest.py my_notebook.ipynb my_strategy.pine

Python scripts and notebooks:
  1. stops filled at the stop price even when the market opened past it
  2. values taken from future rows: shift(-1), centred rolling windows, back-filling
TradingView Pine scripts:
  3. higher-timeframe data that looks ahead, fills on the signal bar's close, and missing trading costs

It looks for common ways of writing these mistakes, so it can miss some and can be wrong. Finding nothing
does not prove a backtest is right. Not financial advice.
Copyright (c) 2026 Apsis Quant. Free to run and change for your own backtests; please do not resell it.
"""

from __future__ import annotations

import argparse
import ast
import copy
from dataclasses import dataclass, field
import json
from pathlib import Path
import re
import sys
import warnings

STOP_WORDS = {"stop", "stoploss", "sl", "stops", "trail", "trailing"}
NOT_A_PRICE = {"time", "days", "bars", "hit", "count", "reason", "date", "flag", "triggered", "signal"}
NOT_THE_OPEN = {"position", "positions", "pos", "trade", "trades", "time", "date", "order", "orders", "interest", "side", "idx", "i"}
EXIT_CALLS = {"close", "exit", "sell", "cover", "finalize", "fill"}
EXIT_WORDS = {"exit", "fill", "sell", "close", "cover", "price", "px", "out", "p", "raw"}
FUTURE_OK = {"target", "targets", "label", "labels", "y", "future", "fwd", "forward", "next", "tomorrow", "outcome"}


@dataclass(frozen=True)
class Finding:
    line: int
    kind: str  # "stop", "future", "pine" or "costs"
    code: str
    text: str
    fix: str


def _words(name: str) -> set[str]:
    split = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return {w for w in re.split(r"[^A-Za-z]+", split.lower()) if w}


def _names(node: ast.AST) -> list[set[str]]:
    """Word sets for every variable, attribute and text key used in an expression."""
    out = []
    for n in ast.walk(node):
        if isinstance(n, ast.Name):
            out.append(_words(n.id))
        elif isinstance(n, ast.Attribute):
            out.append(_words(n.attr))
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and len(n.value) < 40:
            out.append(_words(n.value))
    return out


def _is_stop(node: ast.AST) -> bool:
    return any(w & STOP_WORDS and not w & NOT_A_PRICE for w in _names(node))


def _is_open(node: ast.AST) -> bool:
    return any((w & {"open", "opn"} and not w & NOT_THE_OPEN) or w in ({"o"}, {"op"}) for w in _names(node))


def _is_low(node: ast.AST) -> bool:
    return any("low" in w or w == {"l"} for w in _names(node))


def _is_high(node: ast.AST) -> bool:
    return any("high" in w or w == {"h"} for w in _names(node))


def _touches_stop(node: ast.AST, flags: set[str]) -> bool:
    """True if a condition says 'the bar's low (or high) reached the stop'."""
    if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        return False
    if isinstance(node, ast.Name):
        return node.id in flags
    if isinstance(node, ast.Attribute):
        return node.attr in flags
    if isinstance(node, ast.BoolOp):
        return any(_touches_stop(v, flags) for v in node.values)
    if isinstance(node, ast.BinOp) and isinstance(node.op, (ast.BitAnd, ast.BitOr)):
        return _touches_stop(node.left, flags) or _touches_stop(node.right, flags)
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        a, b, below = node.left, node.comparators[0], isinstance(node.ops[0], (ast.Lt, ast.LtE))
        if not below and not isinstance(node.ops[0], (ast.Gt, ast.GtE)):
            return False
        if not below:
            a, b = b, a  # now it reads: a is below b
        return (_is_low(a) and not _is_stop(a) and _is_stop(b)) or (_is_stop(a) and _is_high(b) and not _is_stop(b))
    return False


def _knows_the_open(scope: ast.AST) -> bool:
    """True if this function compares the open with the stop anywhere, so gaps are probably handled."""
    for n in ast.walk(scope):
        if isinstance(n, ast.Compare):
            sides = [n.left, *n.comparators]
            if any(_is_open(s) and not _is_stop(s) for s in sides) and any(_is_stop(s) for s in sides):
                return True
        elif isinstance(n, ast.Call):
            called = n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", "")
            if called in {"min", "max", "minimum", "maximum", "fmin", "fmax"}:
                if any(_is_open(a) for a in n.args) and any(_is_stop(a) for a in n.args):
                    return True
    return False


def _stop_fills(body: list[ast.stmt]) -> list[ast.AST]:
    """Statements that use the stop itself as the exit price."""
    found: list[ast.AST] = []
    for stmt in body:
        for n in ast.walk(stmt):
            if isinstance(n, (ast.Assign, ast.AnnAssign)) and n.value is not None:
                targets = n.targets if isinstance(n, ast.Assign) else [n.target]
                pairs = []
                for t in targets:
                    if isinstance(t, ast.Tuple) and isinstance(n.value, ast.Tuple) and len(t.elts) == len(n.value.elts):
                        pairs += list(zip(t.elts, n.value.elts))
                    else:
                        pairs.append((t, n.value))
                for t, v in pairs:
                    named = set().union(*_names(t)) if _names(t) else set()
                    if named & EXIT_WORDS and not named & (STOP_WORDS | NOT_A_PRICE) and _uses_stop_price(v):
                        found.append(n)
            elif isinstance(n, ast.Dict):
                if any(k is not None and _is_exit_key(k) and _uses_stop_price(v) for k, v in zip(n.keys, n.values)):
                    found.append(n)
            elif isinstance(n, ast.Call):
                called = n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", "")
                if _words(called) & EXIT_CALLS and any(_uses_stop_price(a) for a in n.args):
                    found.append(n)
            elif isinstance(n, ast.Return) and n.value is not None:
                parts = n.value.elts if isinstance(n.value, ast.Tuple) else [n.value]
                if any(_uses_stop_price(p) for p in parts):
                    found.append(n)
    return found


def _fill_values(node: ast.AST) -> list[ast.expr]:
    """The price expressions inside one statement found by _stop_fills."""
    if isinstance(node, (ast.Assign, ast.AnnAssign)):
        v = node.value
        parts = v.elts if isinstance(v, ast.Tuple) else [v]
    elif isinstance(node, ast.Dict):
        parts = [v for k, v in zip(node.keys, node.values) if k is not None and _is_exit_key(k)]
    elif isinstance(node, ast.Call):
        parts = node.args
    elif isinstance(node, ast.Return):
        parts = node.value.elts if isinstance(node.value, ast.Tuple) else [node.value]
    else:
        parts = []
    return [p for p in parts if not isinstance(p, ast.Starred) and _uses_stop_price(p)][:1]


def _is_exit_key(node: ast.AST) -> bool:
    words = _words(node.value) if isinstance(node, ast.Constant) and isinstance(node.value, str) else set()
    return bool(words & {"exit", "fill", "sell"}) and not words & NOT_A_PRICE


def _uses_stop_price(node: ast.AST) -> bool:
    return not isinstance(node, (ast.Constant, ast.JoinedStr, ast.Compare, ast.BoolOp, ast.Dict, ast.Call)) and _is_stop(node) and not _is_open(node)


def _scopes(tree: ast.Module):
    funcs = [n for n in ast.walk(tree) if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))]
    yield from funcs
    yield ast.Module(body=[s for s in tree.body if not isinstance(s, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))], type_ignores=[])


def check_python(source: str) -> list[Finding]:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        tree = ast.parse(source)
    lines = source.splitlines()
    out: dict[tuple[int, str], Finding] = {}

    def add(node: ast.AST, kind: str, text: str, fix: str) -> None:
        code = lines[node.lineno - 1].strip() if node.lineno <= len(lines) else ""
        out.setdefault((node.lineno, kind), Finding(node.lineno, kind, code, text, fix))

    for scope in _scopes(tree):
        if _knows_the_open(scope):
            continue
        flags: set[str] = set()
        for n in ast.walk(scope):
            if isinstance(n, ast.Assign) and _touches_stop(n.value, flags):
                flags |= {t.id if isinstance(t, ast.Name) else t.attr for t in n.targets if isinstance(t, (ast.Name, ast.Attribute))}
        for n in ast.walk(scope):
            fills: list[ast.AST] = []
            if isinstance(n, ast.If) and _touches_stop(n.test, flags):
                fills = _stop_fills(n.body)
            elif isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "where" and len(n.args) == 3:
                if _touches_stop(n.args[0], flags) and _uses_stop_price(n.args[1]):
                    fills = [n]
            for f in fills[:1]:
                add(f, "stop",
                    "This exits at the stop price whenever the bar touches it. If the market opened past the stop, that price was never available.",
                    "Long: exit at min(open, stop). Short: exit at max(open, stop).")

    for n in ast.walk(tree):
        if not isinstance(n, ast.Call) or not isinstance(n.func, ast.Attribute):
            continue
        attr = n.func.attr
        if attr == "shift":
            args = list(n.args[:1]) + [k.value for k in n.keywords if k.arg == "periods"]
            ahead = any(isinstance(a, ast.UnaryOp) and isinstance(a.op, ast.USub) for a in args)
            stmt = lines[n.lineno - 1].split("=")[0] if n.lineno <= len(lines) else ""
            if ahead and not _words(stmt) & FUTURE_OK:
                add(n, "future", "A negative shift reads a later row. That is fine for a prediction target, but not for a signal or a price you trade on.",
                    "Use a positive shift for anything the strategy decides with.")
        elif attr == "rolling" and any(k.arg == "center" and getattr(k.value, "value", None) is True for k in n.keywords):
            add(n, "future", "A centred window averages later rows into today's value.", "Remove center=True.")
        elif attr in {"bfill", "backfill"} or (attr == "fillna" and any(getattr(k.value, "value", None) in ("bfill", "backfill") for k in n.keywords)):
            add(n, "future", "Back-filling copies a later value into earlier rows.", "Use ffill(), or drop the empty rows.")
    return sorted(out.values(), key=lambda f: f.line)


# --- Can the corrector change it? ---

LOW, HIGH = {"low", "l"}, {"high", "h"}
BEST_SO_FAR = {"highest", "lowest", "peak", "trough", "water", "watermark", "hwm", "extreme"}


MOVING_FIX = ("This stop may move with the same bar's high or low, so do not compare the moved stop with the open. "
              "Test the stop as it stood before this bar first. Long: min(open, old stop). Short: max(open, old stop). Then move it.")


@dataclass
class FixPlan:
    fixed: list[int] = field(default_factory=list)
    by_hand: list[tuple[int, str]] = field(default_factory=list)
    edits: dict[tuple[int, int, int, int], str] = field(default_factory=dict)
    needs: list[str] = field(default_factory=list)  # open prices the corrected copy reads but the script never mentions
    moving: set[int] = field(default_factory=set)  # lines where the usual min/max advice would be wrong
    # exits left to the owner: where the price used is written -> (line, that price, the open if known, long if known)
    left: dict[tuple[int, int, int, int], tuple[int, str, str, bool | None]] = field(default_factory=dict)


def _same(a: ast.AST, b: ast.AST) -> bool:
    return ast.dump(a) == ast.dump(b)


def _bare(node: ast.AST) -> ast.AST:
    while isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in {"float", "Decimal"} and len(node.args) == 1:
        node = node.args[0]
    return node


def _assigned(scope: ast.AST, name: str) -> list[ast.AST | None]:
    """Every value given to a name in this function; None where the value cannot be read off."""
    out: list[ast.AST | None] = []
    for n in ast.walk(scope):
        if isinstance(n, ast.Assign):
            for t in n.targets:
                if isinstance(t, ast.Name) and t.id == name:
                    out.append(n.value)
                elif isinstance(t, ast.Tuple):
                    for i, e in enumerate(t.elts):
                        if isinstance(e, ast.Name) and e.id == name:
                            pair = isinstance(n.value, ast.Tuple) and len(n.value.elts) == len(t.elts)
                            out.append(n.value.elts[i] if pair else None)
        elif isinstance(n, (ast.AnnAssign, ast.AugAssign, ast.NamedExpr)) and isinstance(n.target, ast.Name) and n.target.id == name:
            out.append(n.value if isinstance(n, ast.AnnAssign) else None)
        elif isinstance(n, (ast.For, ast.comprehension)) and any(isinstance(t, ast.Name) and t.id == name for t in ast.walk(n.target)):
            out.append(None)
    return out


def _reaching(scope: ast.AST, name: str, at: ast.AST) -> ast.AST | None:
    """The one value a name must hold when `at` runs, or None if that is not certain."""
    def sets(n: ast.AST) -> bool:
        return any(isinstance(x, ast.Name) and x.id == name and isinstance(x.ctx, (ast.Store, ast.Del)) for x in ast.walk(n))

    def search(body: list[ast.stmt], last: ast.AST | None) -> tuple[bool, ast.AST | None]:
        for st in body:
            if st is at or any(x is at for x in ast.walk(st)):
                if st is at:
                    return True, last
                if isinstance(st, (ast.For, ast.While)) and sets(st):
                    last = None  # an earlier pass of the loop may have changed it
                for part in ("body", "orelse", "finalbody"):
                    found, value = search(getattr(st, part, None) or [], last)
                    if found:
                        return True, value
                return True, None
            if sets(st):
                last = None
                if isinstance(st, ast.Assign):
                    for t in st.targets:
                        if isinstance(t, ast.Name) and t.id == name:
                            last = st.value
                        elif isinstance(t, ast.Tuple) and isinstance(st.value, ast.Tuple) and len(t.elts) == len(st.value.elts):
                            last = next((v for e, v in zip(t.elts, st.value.elts) if isinstance(e, ast.Name) and e.id == name), last)
        return False, last

    found, value = search(scope.body, None)
    return value if found else None


def _known_names(scope: ast.AST) -> set[str]:
    names = {n.id for n in ast.walk(scope) if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store)}
    if isinstance(scope, (ast.FunctionDef, ast.AsyncFunctionDef)):
        names |= {a.arg for a in [*scope.args.posonlyargs, *scope.args.args, *scope.args.kwonlyargs]}
    return names


def _open_for(node: ast.AST, words: set[str], scope: ast.AST, depth: int = 0, at: ast.AST | None = None) -> ast.AST | None:
    """The same expression, reading the bar's open in place of its low (or high). None when unsure."""
    changed = 0

    def swap(text: str) -> str | None:
        if text.lower() not in words:
            return None
        new = "open" if len(text) > 1 else "o"
        return new.upper() if text.isupper() else new.capitalize() if text[0].isupper() else new

    class Swap(ast.NodeTransformer):
        def visit_Constant(self, n):
            nonlocal changed
            new = swap(n.value) if isinstance(n.value, str) else None
            if new is None:
                return n
            changed += 1
            return ast.Constant(new)

        def visit_Attribute(self, n):
            nonlocal changed
            new = swap(n.attr) if len(n.attr) > 1 else None
            if new is None:
                return self.generic_visit(n)
            changed += 1
            return ast.Attribute(n.value, new, n.ctx)

        def visit_Name(self, n):
            nonlocal changed
            if not _words(n.id) & words:
                return n
            here = _reaching(scope, n.id, at) if at is not None else None
            values = [here] if here is not None else _assigned(scope, n.id)
            if len(values) == 1 and values[0] is not None and depth < 3:
                new = _open_for(values[0], words, scope, depth + 1, at)
                if new is not None:
                    changed += 1
                    return new
            known = _known_names(scope)
            for w in ("low", "high", "Low", "High"):  # low -> open, cur_low -> cur_open, low_ -> open_
                if w.lower() in words and w in n.id:
                    guess = n.id.replace(w, "Open" if w[0].isupper() else "open")
                    options = [guess, "open_", "opn", "open_price", "bar_open", "o"] if n.id in {"low", "high"} else [guess]
                    for name in options:
                        if name in known:
                            changed += 1
                            return ast.Name(name, ast.Load())
            if n.id in {"l", "h"} and "o" in known:
                changed += 1
                return ast.Name("o", ast.Load())
            return n

    new = Swap().visit(copy.deepcopy(node))
    return new if changed == 1 else None


@dataclass
class _Trigger:
    bar: ast.AST
    stop: ast.AST
    long: bool


def _two_sided(test: ast.AST, flags: dict[str, list[ast.AST]]) -> tuple[ast.AST, _Trigger, _Trigger] | None:
    """(side test, long trigger, short trigger) for "long and low <= stop or short and high >= stop"."""
    if isinstance(test, ast.Name) and len(flags.get(test.id, [])) == 1:
        test = flags[test.id][0]
    if not (isinstance(test, ast.BoolOp) and isinstance(test.op, ast.Or) and len(test.values) == 2):
        return None
    arms = [(v, _triggers(v, {})) for v in test.values]
    if any(not isinstance(v, ast.BoolOp) or not isinstance(v.op, ast.And) or len(t) != 1 for v, t in arms):
        return None
    (a, (x,)), (b, (y,)) = arms
    if x.long == y.long or not _same(x.stop, y.stop):
        return None
    return (a, x, y) if x.long else (b, y, x)


def _triggers(test: ast.AST, flags: dict[str, list[ast.AST]]) -> list[_Trigger]:
    out: list[_Trigger] = []
    if isinstance(test, ast.Name) and test.id in flags:
        for v in flags[test.id]:
            out += _triggers(v, {k: x for k, x in flags.items() if k != test.id})
    elif isinstance(test, ast.BoolOp):
        for v in test.values:
            out += _triggers(v, flags)
    elif isinstance(test, ast.Compare) and _touches_stop(test, set()):
        a, b = test.left, test.comparators[0]
        if isinstance(test.ops[0], (ast.Gt, ast.GtE)):
            a, b = b, a
        long = _is_low(a) and not _is_stop(a)
        out.append(_Trigger(a, _bare(b), True) if long else _Trigger(b, _bare(a), False))
    return out


def _uses(body: list[ast.stmt], stop: ast.AST) -> list[ast.AST]:
    """Places in the exit code that use the stop as a price. Comparisons, messages and stored stops are left alone."""
    found: list[ast.AST] = []

    def walk(n: ast.AST) -> None:
        if isinstance(n, (ast.Compare, ast.JoinedStr, ast.FunctionDef, ast.Lambda)):
            return
        if isinstance(n, ast.expr) and _same(n, stop):
            found.append(n)
            return
        if isinstance(n, ast.Dict):
            for k, v in zip(n.keys, n.values):
                key = _words(k.value) if isinstance(k, ast.Constant) and isinstance(k.value, str) else set()
                if not key & STOP_WORDS:
                    walk(v)
            return
        if isinstance(n, ast.keyword) and n.arg and _words(n.arg) & STOP_WORDS:
            return
        if isinstance(n, ast.Assign):
            if any(_names(t) and set().union(*_names(t)) & STOP_WORDS for t in n.targets):
                return
            walk(n.value)
            return
        for c in ast.iter_child_nodes(n):
            walk(c)

    for s in body:
        walk(s)
    return found


def _loud(node: ast.AST) -> ast.AST | None:
    """Drops stand-in values such as get("open", 0), so a missing open stops the script instead of becoming a price.
    None when the open passes through a function we cannot see into."""
    class Loud(ast.NodeTransformer):
        def visit_Call(self, n):
            self.generic_visit(n)
            if isinstance(n.func, ast.Attribute) and n.func.attr == "get" and n.args and isinstance(n.args[0], ast.Constant):
                return ast.Subscript(n.func.value, n.args[0], ast.Load())
            return n

        def visit_BoolOp(self, n):
            self.generic_visit(n)
            return n.values[0] if isinstance(n.op, ast.Or) else n

    new = Loud().visit(copy.deepcopy(node))
    for n in ast.walk(new):
        if isinstance(n, ast.Call):
            called = n.func.id if isinstance(n.func, ast.Name) else getattr(n.func, "attr", "")
            if called not in {"float", "Decimal", "round", "abs", "to_numpy", "item", "astype", "tolist"}:
                return None
    return new


def _moves_with_bar(scope: ast.AST, test: ast.If, t: _Trigger) -> bool:
    """True if the stop was already moved by this same bar's high (or low, for a short) before it is tested.
    The stop was not there yet at the open, so the open cannot be compared with it."""
    away = _is_high if t.long else _is_low
    loops = [n for n in ast.walk(scope) if isinstance(n, (ast.For, ast.While)) and any(x is test for x in ast.walk(n))]
    area = min(loops, key=lambda n: n.end_lineno - n.lineno) if loops else scope
    sets: list[tuple[str, ast.AST]] = []
    for n in ast.walk(area):
        if getattr(n, "lineno", test.lineno) >= test.lineno:
            continue
        if isinstance(n, (ast.Assign, ast.AnnAssign, ast.AugAssign)) and n.value is not None:
            for x in n.targets if isinstance(n, ast.Assign) else [n.target]:
                if isinstance(x, ast.Tuple) and isinstance(n.value, ast.Tuple) and len(x.elts) == len(n.value.elts):
                    sets += [(ast.unparse(a), b) for a, b in zip(x.elts, n.value.elts)]
                else:
                    sets.append((ast.unparse(x), n.value))
        elif isinstance(n, ast.Expr) and isinstance(n.value, ast.Call):
            called = n.value.func.id if isinstance(n.value.func, ast.Name) else getattr(n.value.func, "attr", "")
            if _words(called) & {"trail", "trailing", "stop", "update"} and any(away(a) for a in n.value.args):
                return True
    later = {ast.unparse(x) for n in ast.walk(area) if isinstance(n, (ast.Assign, ast.AugAssign)) and n.lineno > test.lineno
             for x in (n.targets if isinstance(n, ast.Assign) else [n.target])}
    bar = _bare(t.bar)
    while isinstance(bar, (ast.Attribute, ast.Subscript)):
        bar = bar.value
    todo, seen = [t.stop], set()
    while todo:
        node = todo.pop()
        if away(node):
            return True
        for n in ast.walk(node):
            # a stop worked out by a function that is given the whole bar
            if isinstance(n, ast.Call) and isinstance(bar, ast.Name) and any(isinstance(a, ast.Name) and a.id == bar.id for a in n.args):
                return True
            # a best-price-so-far that is kept somewhere this function does not show
            if isinstance(n, (ast.Name, ast.Attribute)) and _words(n.id if isinstance(n, ast.Name) else n.attr) & BEST_SO_FAR:
                name = ast.unparse(n)
                if name not in later and not any(k == name for k, _ in sets):
                    return True
        parts = {ast.unparse(n) for n in ast.walk(node) if isinstance(n, (ast.Name, ast.Attribute, ast.Subscript))}
        for name, value in sets:
            if name in parts and name not in seen:
                todo += [v for k, v in sets if k == name]
                seen.add(name)
    return False


def _missing_open(open_: ast.AST, tree: ast.AST, source: str) -> str:
    """The open price this correction reads, if nothing in the script shows that the data has it."""
    key = next((n.value if isinstance(n, ast.Constant) else n.attr for n in ast.walk(open_)
                if (isinstance(n, ast.Constant) and isinstance(n.value, str) and _words(n.value) & {"open", "o"})
                or (isinstance(n, ast.Attribute) and _words(n.attr) & {"open"})), None)
    if key is None or (key == "Open" and "yfinance" in source):
        return ""
    for n in ast.walk(tree):
        if (isinstance(n, ast.Constant) and n.value == key) or (isinstance(n, ast.Attribute) and n.attr == key) or (
                isinstance(n, ast.keyword) and n.arg == key):
            return ""
    return ast.unparse(open_)


def _changes_stop(body: list[ast.stmt], stop: ast.AST) -> bool:
    text = ast.unparse(stop)
    for s in body:
        for n in ast.walk(s):
            targets = n.targets if isinstance(n, ast.Assign) else [n.target] if isinstance(n, (ast.AugAssign, ast.AnnAssign)) else []
            if any(ast.unparse(t) == text for t in targets):
                return True
    return False


def plan_fixes(source: str) -> FixPlan:
    """Which flagged stop exits can be corrected safely, and why the others cannot. The paid corrector uses this same code."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        tree = ast.parse(source)
    result = FixPlan()
    wanted = {f.line for f in check_python(source) if f.kind == "stop"}
    seen: set[int] = set()
    for scope in _scopes(tree):
        if _knows_the_open(scope):
            continue
        flags: dict[str, list[ast.AST]] = {}
        for n in ast.walk(scope):
            if isinstance(n, ast.Assign) and len(n.targets) == 1 and isinstance(n.targets[0], ast.Name):
                flags.setdefault(n.targets[0].id, []).append(n.value)
        touched = {k for k, vs in flags.items() if any(_touches_stop(v, set()) for v in vs)}
        for n in ast.walk(scope):
            if not isinstance(n, ast.If) or not _touches_stop(n.test, touched):
                continue
            fills = _stop_fills(n.body)
            if not fills or fills[0].lineno in seen:
                continue
            line = fills[0].lineno
            seen.add(line)
            here = {k: _reaching(scope, k, n) for k in touched}
            defs = {k: [here[k]] if here[k] is not None else flags[k] for k in touched}
            pair = _two_sided(n.test, defs)
            found = list(pair[1:]) if pair else _triggers(n.test, defs)
            if any(_moves_with_bar(scope, n, x) for x in found):
                result.moving.add(line)

            def leave(why: str, open_: ast.AST | None = None) -> None:
                result.by_hand.append((line, why))
                for v in _fill_values(fills[0]):
                    result.left[(v.lineno, v.col_offset, v.end_lineno, v.end_col_offset)] = (
                        line, ast.unparse(v), ast.unparse(open_) if open_ is not None else "", found[0].long if len(found) == 1 else None)

            if len(found) != (2 if pair else 1):
                leave("one test covers several stops or both long and short")
                continue
            t, opens, why = found[0], [], ""
            for x in found:
                open_ = _open_for(x.bar, LOW if x.long else HIGH, scope, at=n)
                loud = _loud(open_) if open_ is not None else None
                if open_ is None:
                    why = why or "could not tell where this script keeps the bar's open"
                elif loud is None:
                    why = why or "the bar's prices pass through a function this check cannot see into"
                elif _moves_with_bar(scope, n, x):
                    why = why or "this stop may already have moved with the same bar; test the old stop first, then move it"
                opens.append(loud)
            if why:
                leave(why, opens[0] if len(found) == 1 else None)
                continue
            uses = _uses(n.body, t.stop)
            if not uses or not any(any(u is x for x in ast.walk(f)) for f in fills for u in uses):
                leave("the exit price is worked out separately from the stop that was tested", opens[0] if len(found) == 1 else None)
                continue
            if _changes_stop(n.body, t.stop):
                leave("the stop itself is changed inside the exit code", opens[0] if len(found) == 1 else None)
                continue
            for u in uses:
                fills_at = [f"{'min' if x.long else 'max'}({ast.unparse(o)}, {ast.unparse(u)})" for x, o in zip(found, opens)]
                result.edits[(u.lineno, u.col_offset, u.end_lineno, u.end_col_offset)] = (
                    f"({fills_at[0]} if {ast.unparse(pair[0])} else {fills_at[1]})" if pair else fills_at[0])
            result.fixed.append(line)
            for o in opens:
                need = _missing_open(o, tree, source)
                if need and need not in result.needs:
                    result.needs.append(need)
    result.by_hand += [(x, "this form is not supported") for x in sorted(wanted - seen)]
    result.moving &= {x for x, _ in result.by_hand}
    taken = [((a, b), (c, d)) for a, b, c, d in result.edits]
    result.left = {k: v for k, v in result.left.items() if not any(k[:2] < end and start < k[2:] for start, end in taken)}
    result.fixed.sort()
    result.by_hand.sort()
    return result


def apply_edits(source: str, edits: dict[tuple[int, int, int, int], str]) -> str:
    rows = [r.encode() for r in source.splitlines(keepends=True)]
    for (l1, c1, l2, c2), text in sorted(edits.items(), reverse=True):
        rows[l1 - 1 : l2] = [rows[l1 - 1][:c1] + text.encode() + rows[l2 - 1][c2:]]
    return b"".join(rows).decode()


def _notebook_source(text: str) -> str:
    cells = json.loads(text).get("cells", [])
    code = "\n".join("".join(c.get("source", [])) for c in cells if c.get("cell_type") == "code")
    return "\n".join(re.sub(r"^(\s*)[%!?].*$", r"\1pass", line) for line in code.splitlines())


def _call_text(source: str, start: int) -> str:
    """Text of a call from its opening bracket to the matching one."""
    depth = 0
    for i in range(source.index("(", start), len(source)):
        depth += {"(": 1, ")": -1}.get(source[i], 0)
        if depth == 0:
            return source[start : i + 1]
    return source[start:]


def check_pine(source: str) -> list[Finding]:
    lines = source.splitlines()
    clean = "\n".join(re.sub(r"//.*$", "", line) for line in lines)
    out: list[Finding] = []

    def add(pos: int, kind: str, text: str, fix: str) -> None:
        line = clean.count("\n", 0, pos) + 1
        out.append(Finding(line, kind, lines[line - 1].strip(), text, fix))

    for m in re.finditer(r"\b(?:request\.)?security\s*\(", clean):
        call = _call_text(clean, m.start())
        if "lookahead_on" in call and not re.search(r"\[\s*[1-9a-zA-Z]", call):
            add(m.start(), "pine", "With lookahead_on and no [1], past bars see the higher timeframe's final value before it was known.",
                "Request the previous value, for example close[1], or remove lookahead_on.")
    for m in re.finditer(r"process_orders_on_close\s*=\s*true", clean):
        add(m.start(), "pine", "Orders fill at the close of the same bar that made the signal. That is hard to do by hand or by alert.",
            "Turn it off and compare the result.")
    m = re.search(r"\bstrategy\s*\(", clean)
    if m:
        call = _call_text(clean, m.start())
        missing = [n for n, key in (("commission", "commission_value"), ("slippage", "slippage")) if key not in call]
        if missing:
            add(m.start(), "costs", f"The script sets no {' or '.join(missing)}. Unless you set it in the strategy's Properties, the test assumes it is zero.",
                "Set realistic costs in the script or in Properties.")
    return sorted(out, key=lambda f: f.line)


def verdict(plan: FixPlan) -> str:
    """"full", "part", "none", or "" when no stop exit was flagged."""
    if not plan.fixed and not plan.by_hand:
        return ""
    return "full" if not plan.by_hand else "part" if plan.fixed else "none"


def _verdict_text(plan: FixPlan) -> str:
    n, total = len(plan.fixed), len(plan.fixed) + len(plan.by_hand)
    text = {
        "full": f"YES. It can change all {total} stop exit(s) flagged above.",
        "part": f"PARTLY. It can change {n} of the {total} stop exits flagged above. The rest are for you to change by hand.",
        "none": "NO. It cannot change any stop exit flagged above, so do not buy it for this script. Use the fix shown on each line.",
    }[verdict(plan)]
    if plan.needs:
        text += ("\nCHECK FIRST: this script never mentions the open price the corrected copy needs. Make sure your data has it: "
                 + ", ".join(plan.needs[:3]) + ". If it does not, do not buy yet.")
    if plan.fixed:
        text += "\nSee what it does to your own result before you pay: python3 prove_backtest.py your_script.py (it runs your script)."
    return ("Can the paid corrector fix this script?\n" + text +
            "\nThe corrector uses this same test. It covers stop exits listed here, not mistakes this check missed.\n")


def _read(path: Path) -> str:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    return _notebook_source(text) if path.suffix.lower() == ".ipynb" else text


def _is_pine(path: Path) -> bool:
    return path.suffix.lower() in {".pine", ".txt"}


def check_file(path: Path) -> list[Finding]:
    return check_pine(_read(path)) if _is_pine(path) else check_python(_read(path))


def plan_file(path: Path) -> FixPlan:
    return FixPlan() if _is_pine(path) else plan_fixes(_read(path))


def safe_output() -> None:
    """Some Windows windows cannot show every character. Show "?" instead of stopping with an error."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")


def main(argv: list[str] | None = None) -> int:
    safe_output()
    ap = argparse.ArgumentParser(description="Reads a backtest script, without running it, and points at lines that may fill trades at impossible prices.")
    ap.add_argument("files", nargs="+", help=".py, .ipynb or .pine")
    found = failed = 0
    for name in ap.parse_args(argv).files:
        path = Path(name)
        print(f"\nBacktest Check: {path.name}\n" + "-" * 60)
        try:
            findings, plan = check_file(path), plan_file(path)
        except (OSError, SyntaxError, ValueError, RecursionError) as exc:
            print(f"Could not read this file: {exc}")
            failed += 1
            continue
        by_hand = dict(plan.by_hand)
        for f in findings:
            print(f"Line {f.line}: {f.code[:110]}\n    {f.text}\n    Try: {MOVING_FIX if f.kind == 'stop' and f.line in plan.moving else f.fix}")
            if f.kind == "stop":
                print(f"    Corrector: leaves this one to you ({by_hand[f.line]})." if f.line in by_hand else "    Corrector: can change this one for you.")
            print()
        found += len(findings)
        if any(f.kind == "stop" for f in findings):
            print("How much it matters: most with daily bars on stocks and tight stops. Usually little with wide stops,\n"
                  "short intraday bars, or markets that trade around the clock. Run check_trades.py on your trade list to see the amount.\n")
        if verdict(plan):
            print(_verdict_text(plan))
        if not findings:
            print("None of the patterns this check knows were found. That does not prove the backtest is right.")
    return 2 if failed else int(found > 0)


if __name__ == "__main__":
    raise SystemExit(main())
