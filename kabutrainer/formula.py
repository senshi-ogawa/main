"""手法データベースの式を、安全に計算する。画面 (Qt) には依存しない。

使えるのは、ここにある値と関数、四則演算、比較、and / or / not だけ。
外から読み込んだ式でも、ファイルを開いたり、ほかの命令を動かしたりはできない。
計算は、指定した日の終値までの株価だけを使う。
"""
from __future__ import annotations

import ast
import functools
import math
import operator
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from . import indicators as ind
from . import stall
from .chart_data import ChartData

KEEP = 2000        # 計算に使う日数の上限
MAX_TEXT = 400     # 式の長さの上限
SIDE = 5           # 両側がこの日数だけ低い (高い) 足を、山 (谷) とみなす
LOOK = 250         # 節目や窓を探す日数
TOUCHES = 3        # この回数以上止められた価格を節目とする
TURN = 3.0         # 平均の値幅のこの倍だけ戻ったら、波の折り返しとする
NONE = float("nan")


class FormulaError(ValueError):
    """利用者に見せる、式の間違いの説明。"""


class Market:
    """ある銘柄の株価。i 本目の足までを使って計算する。重い計算は1回で済ませる。"""

    def __init__(self, data: ChartData) -> None:
        cut = max(0, len(data) - KEEP)
        self.data = ChartData(data.dates[cut:], *(getattr(data, k)[cut:] for k in ("open", "high", "low", "close", "volume")))
        self.cache: Dict[tuple, object] = {}

    def __len__(self) -> int:
        return len(self.data)

    def keep(self, key: tuple, make: Callable):
        if key not in self.cache:
            self.cache[key] = make()
        return self.cache[key]

    def atr(self, n: int) -> np.ndarray:
        d = self.data
        before = np.concatenate([d.close[:1], d.close[:-1]])
        return self.keep(("atr", n), lambda: ind.sma(np.maximum(d.high, before) - np.minimum(d.low, before), n))

    def swings(self) -> List[Tuple[int, float, int]]:
        """波の折り返し (わかった日, 価格, 山 1 / 谷 -1)。後の株価で変わらない。"""
        def make():
            d, atr, out = self.data, self.atr(20), []
            way = 0  # 今の波の向き。まだ決まっていなければ 0
            top = low = None
            for i in range(len(d)):
                if not np.isfinite(atr[i]):
                    continue
                h, l, need = d.high[i], d.low[i], atr[i] * TURN
                top = h if top is None else max(top, h)
                low = l if low is None else min(low, l)
                if way >= 0 and top - d.close[i] >= need:
                    out.append((i, float(top), 1))
                    way, low = -1, l
                elif way <= 0 and d.close[i] - low >= need:
                    out.append((i, float(low), -1))
                    way, top = 1, h
            return out
        return self.keep(("swings",), make)

    def pivots(self) -> List[Tuple[int, float]]:
        """山と谷 (足の番号, 価格)。SIDE 日後にわかる。"""
        def make():
            d, out, width = self.data, [], 2 * SIDE + 1
            if len(d) < width:
                return out
            high = np.lib.stride_tricks.sliding_window_view(d.high, width).max(axis=1)
            low = np.lib.stride_tricks.sliding_window_view(d.low, width).min(axis=1)
            for k in range(len(high)):
                i = k + SIDE
                if d.high[i] == high[k]:
                    out.append((i, float(d.high[i])))
                if d.low[i] == low[k]:
                    out.append((i, float(d.low[i])))
            return out
        return self.keep(("pivots",), make)

    def levels(self, i: int) -> List[float]:
        """何度も止められた価格。安い順。"""
        def make():
            size = self.atr(20)[i]
            prices = sorted(p for k, p in self.pivots() if i - LOOK < k <= i - SIDE)
            groups: List[List[float]] = []
            for p in prices:
                if groups and p - groups[-1][0] <= size * 0.6:
                    groups[-1].append(p)
                else:
                    groups.append([p])
            return [float(np.median(g)) for g in groups if len(g) >= TOUCHES]
        return self.keep(("levels", i), make)

    def gaps(self, i: int) -> List[float]:
        """まだ埋まっていない窓の、埋まる価格。"""
        def make():
            d, out = self.data, []
            first = max(1, i - LOOK)
            after_low = np.minimum.accumulate(d.low[first:i + 1][::-1])[::-1]
            after_high = np.maximum.accumulate(d.high[first:i + 1][::-1])[::-1]
            out += [float(p) for p in d.high[first - 1:i][after_low > d.high[first - 1:i]]]
            out += [float(p) for p in d.low[first - 1:i][after_high < d.low[first - 1:i]]]
            return out
        return self.keep(("gaps", i), make)

    def periods(self, kind: str) -> Tuple[np.ndarray, np.ndarray]:
        """週や月の番号と、それぞれの始まりの足。"""
        def make():
            keys = [d.isocalendar()[:2] if kind == "week" else (d.year, d.month) for d in self.data.dates]
            new = np.array([n == 0 or k != keys[n - 1] for n, k in enumerate(keys)], dtype=bool)
            return np.cumsum(new) - 1, np.flatnonzero(new)
        return self.keep((kind,), make)

    def stalls(self) -> Tuple[np.ndarray, np.ndarray]:
        return self.keep(("stall",), lambda: stall.levels(self.data))


class At:
    """i 本目の足の時点。式の関数はここで計算する。"""

    def __init__(self, market: Market, i: int) -> None:
        self.m, self.i = market, i

    def series(self, name: str) -> np.ndarray:
        return getattr(self.m.data, name)[:self.i + 1]

    def part(self, s: np.ndarray, n: int) -> Optional[np.ndarray]:
        return s[-n:] if len(s) >= n else None

    def over(self, s, n, f) -> float:
        part = self.part(s, n)
        return NONE if part is None else float(f(part))

    def close(self) -> float:
        return float(self.m.data.close[self.i])

    def near(self, prices, k: int, side: int) -> float:
        """終値より上 (下) で、k 番目に近い価格。"""
        now = self.close()
        found = sorted({p for p in prices if (p - now) * side > 0}, key=lambda p: abs(p - now))
        return found[k - 1] if len(found) >= k else NONE

    def round_price(self, k: int, side: int) -> float:
        now = self.close()
        if now <= 0:
            return NONE
        step = 5 * 10.0 ** (math.floor(math.log10(now)) - 1)
        first = math.floor(now / step + 1e-9) + 1 if side > 0 else math.ceil(now / step - 1e-9) - 1
        value = (first + (k - 1) * side) * step
        return value if value > 0 else NONE

    def swing(self, k: int) -> float:
        known = [p for p in self.m.swings() if p[0] <= self.i]
        return known[-k][1] if len(known) >= k else NONE

    def volume_node(self, n: int, k: int) -> float:
        d, a, b = self.m.data, self.i + 1 - n, self.i + 1
        if a < 0 or not d.volume[a:b].any():
            return NONE
        mid = (d.high[a:b] + d.low[a:b] + d.close[a:b]) / 3
        lo, hi = mid.min(), mid.max()
        if hi <= lo:
            return float(lo) if k == 1 else NONE
        sums, edges = np.histogram(mid, bins=24, range=(lo, hi), weights=d.volume[a:b])
        order = np.argsort(-sums, kind="stable")
        if k > len(order) or not sums[order[k - 1]]:
            return NONE
        return float(edges[order[k - 1]] + edges[order[k - 1] + 1]) / 2

    def change_quantile(self, days: int, q: float, n: int) -> float:
        close = self.series("close")[-(n + days):]
        if len(close) < days + 60 or not 0 <= q <= 1:
            return NONE
        return float(np.quantile(close[days:] / close[:-days] - 1, q))

    def volatility(self, n: int) -> float:
        close = self.series("close")[-(n + 1):]
        return float(np.std(np.diff(np.log(close)))) if len(close) == n + 1 and close.min() > 0 else NONE

    def period(self, kind: str, what: str, k: int) -> float:
        number, starts = self.m.periods(kind)
        now = int(number[self.i])
        if now < k:
            return NONE
        a = starts[now - k]
        b = self.i + 1 if k == 0 else starts[now - k + 1]
        d = self.m.data
        return float({"high": lambda: d.high[a:b].max(), "low": lambda: d.low[a:b].min(),
                      "close": lambda: d.close[b - 1]}[what]())

    def pick(self, values: np.ndarray) -> float:
        return float(values[self.i])


# 名前: (引数の種類, 計算)。s 株価の列、i 1以上の整数、z 0以上の整数、f 数
FUNCTIONS: Dict[str, Tuple[str, Callable]] = {
    "ago": ("sz", lambda t, s, n: float(s[-1 - n]) if len(s) > n else NONE),
    "highest": ("si", lambda t, s, n: t.over(s, n, np.max)),
    "lowest": ("si", lambda t, s, n: t.over(s, n, np.min)),
    "avg": ("si", lambda t, s, n: t.over(s, n, np.mean)),
    "stdev": ("si", lambda t, s, n: t.over(s, n, np.std)),
    "ema": ("si", lambda t, s, n: float(ind.ema(s, n)[-1])),
    "rsi": ("i", lambda t, n: t.pick(t.m.keep(("rsi", n), lambda: ind.rsi(t.m.data.close, n)))),
    "atr": ("i", lambda t, n: t.pick(t.m.atr(n))),
    "volatility": ("i", lambda t, n: t.volatility(n)),
    "change_quantile": ("ifi", lambda t, days, q, n: t.change_quantile(days, q, n)),
    "swing": ("i", lambda t, k: t.swing(k)),
    "resist": ("i", lambda t, k: t.near(t.m.levels(t.i), k, 1)),
    "support": ("i", lambda t, k: t.near(t.m.levels(t.i), k, -1)),
    "gap_above": ("i", lambda t, k: t.near(t.m.gaps(t.i), k, 1)),
    "gap_below": ("i", lambda t, k: t.near(t.m.gaps(t.i), k, -1)),
    "round_above": ("i", lambda t, k: t.round_price(k, 1)),
    "round_below": ("i", lambda t, k: t.round_price(k, -1)),
    "volume_node": ("ii", lambda t, n, k: t.volume_node(n, k)),
    "week_high": ("z", lambda t, k: t.period("week", "high", k)),
    "week_low": ("z", lambda t, k: t.period("week", "low", k)),
    "week_close": ("z", lambda t, k: t.period("week", "close", k)),
    "month_high": ("z", lambda t, k: t.period("month", "high", k)),
    "month_low": ("z", lambda t, k: t.period("month", "low", k)),
    "month_close": ("z", lambda t, k: t.period("month", "close", k)),
    "stall_high": ("", lambda t: t.pick(t.m.stalls()[1])),
    "stall_low": ("", lambda t: t.pick(t.m.stalls()[0])),
    "abs": ("f", lambda t, x: abs(x)),
    "sqrt": ("f", lambda t, x: math.sqrt(x) if x >= 0 else NONE),
    "min": ("ff", lambda t, a, b: min(a, b) if a == a and b == b else NONE),
    "max": ("ff", lambda t, a, b: max(a, b) if a == a and b == b else NONE),
}
SERIES = ("open", "high", "low", "close", "volume")

# AIに渡す、関数の説明
GUIDE = """open, high, low, close, volume … 今日の始値、高値、安値、終値、出来高
none … 値なし（その線を出さない）
ago(close, 3) … 3日前の終値。0は今日
highest(high, 20) / lowest(low, 20) … 今日までの20日の最高 / 最低
avg(close, 25) / ema(close, 25) / stdev(close, 20) … 単純移動平均 / 指数移動平均 / 標準偏差
rsi(14) / atr(14) … RSI / 1日の平均の値幅
volatility(20) … 1日の変化率の標準偏差（0.02 は 2%）
change_quantile(5, 0.1, 500) … 過去500日で、5日後までの変化率を小さい順に並べたときの10%の位置
swing(1), swing(2), … 波の折り返しの価格。1が最も新しく、山と谷が交互に並ぶ
resist(1) / support(1) … 終値より上 / 下で、過去1年に3回以上止められた、1番目に近い価格
gap_above(1) / gap_below(1) … 終値より上 / 下で、まだ埋まっていない窓が埋まる価格
round_above(1) / round_below(1) … 終値より上 / 下の、きりのよい価格
volume_node(120, 1) … 過去120日で、出来高が最も多かった価格帯。2なら2番目
week_high(1), week_low(1), week_close(1) … 前の週の高値、安値、終値。0は今週
month_high(1), month_low(1), month_close(1) … 前の月の高値、安値、終値
stall_high(), stall_low() … 停滞しているときの上限と下限
abs(x), sqrt(x), min(a, b), max(a, b)
使える記号: + - * / ( ) < <= > >= == != and or not、「A if 条件 else B」"""

_MATH = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}
_COMPARE = {ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge,
            ast.Eq: operator.eq, ast.NotEq: operator.ne}


def _check(node: ast.AST) -> None:
    if isinstance(node, ast.Constant):
        if type(node.value) not in (int, float) or abs(node.value) > 1e12:
            raise FormulaError(f"使えない値です: {node.value!r}")
    elif isinstance(node, ast.Name):
        if node.id not in SERIES and node.id != "none":
            raise FormulaError(f"知らない名前です: {node.id}")
    elif isinstance(node, ast.BinOp) and type(node.op) in _MATH:
        _check(node.left), _check(node.right)
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd, ast.Not)):
        _check(node.operand)
    elif isinstance(node, ast.BoolOp):
        for v in node.values:
            _check(v)
    elif isinstance(node, ast.Compare) and all(type(op) in _COMPARE for op in node.ops):
        for v in (node.left, *node.comparators):
            _check(v)
    elif isinstance(node, ast.IfExp):
        _check(node.test), _check(node.body), _check(node.orelse)
    elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and not node.keywords:
        name = node.func.id
        if name not in FUNCTIONS:
            raise FormulaError(f"知らない関数です: {name}")
        kinds = FUNCTIONS[name][0]
        if len(node.args) != len(kinds):
            raise FormulaError(f"{name} に渡す値は{len(kinds)}個です")
        for kind, arg in zip(kinds, node.args):
            if kind == "s":
                if not isinstance(arg, ast.Name) or arg.id not in SERIES:
                    raise FormulaError(f"{name} の最初には {', '.join(SERIES)} のどれかを書きます")
            elif kind in "iz":
                least = 1 if kind == "i" else 0
                if not isinstance(arg, ast.Constant) or type(arg.value) is not int or not least <= arg.value <= KEEP:
                    raise FormulaError(f"{name} の日数や番号は、{least}から{KEEP}までの整数で書きます")
            else:
                _check(arg)
    else:
        raise FormulaError("使えない書き方があります")


@functools.lru_cache(maxsize=4096)
def parse(text: str) -> ast.AST:
    if not isinstance(text, str) or not text.strip():
        raise FormulaError("式が空です")
    if len(text) > MAX_TEXT:
        raise FormulaError(f"式が長すぎます（{MAX_TEXT}文字まで）")
    try:
        node = ast.parse(text.strip(), mode="eval").body
        _check(node)
    except FormulaError as e:
        raise FormulaError(f"{e}（式: {text.strip()}）") from None
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise FormulaError(f"式の書き方が正しくありません（式: {text.strip()}）") from None
    return node


def _value(node: ast.AST, t: At) -> float:
    if isinstance(node, ast.Constant):
        return float(node.value)
    if isinstance(node, ast.Name):
        return NONE if node.id == "none" else float(getattr(t.m.data, node.id)[t.i])
    if isinstance(node, ast.BinOp):
        a, b = _value(node.left, t), _value(node.right, t)
        if isinstance(node.op, ast.Div) and b == 0:
            return NONE
        return _MATH[type(node.op)](a, b)
    if isinstance(node, ast.UnaryOp):
        v = _value(node.operand, t)
        return v if v != v else float(not v) if isinstance(node.op, ast.Not) else -v if isinstance(node.op, ast.USub) else v
    if isinstance(node, ast.BoolOp):
        # 値なしが混じる条件は成り立たない。or は、ほかが成り立てば成り立つ
        values = [_value(v, t) for v in node.values]
        true = [v == v and bool(v) for v in values]
        return float(all(true) if isinstance(node.op, ast.And) else any(true))
    if isinstance(node, ast.Compare):
        values = [_value(v, t) for v in (node.left, *node.comparators)]
        if any(v != v for v in values):
            return NONE
        return float(all(_COMPARE[type(op)](a, b) for op, a, b in zip(node.ops, values, values[1:])))
    if isinstance(node, ast.IfExp):
        test = _value(node.test, t)
        return NONE if test != test else _value(node.body if test else node.orelse, t)
    kinds, func = FUNCTIONS[node.func.id]
    args = [t.series(a.id) if kind == "s" else a.value if kind in "iz" else _value(a, t)
            for kind, a in zip(kinds, node.args)]
    return float(func(t, *args))


def evaluate(text: str, market: Market, i: Optional[int] = None) -> float:
    """i 本目の足の時点の値。計算できなければ nan。"""
    i = len(market) - 1 if i is None else i
    if not 0 <= i < len(market):
        return NONE
    try:
        value = _value(parse(text), At(market, i))
    except OverflowError:
        return NONE
    return value if math.isfinite(value) else NONE
