"""チャートに描く値の計算。画面 (Qt) には依存しない。

横軸は日付ではなく「何本目の足か」で持つ。休場日のすき間ができず、
練習機能で1日ずつ進めるときも足の番号だけで扱える。
"""
from __future__ import annotations

import bisect
import datetime as dt
import unicodedata
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import numpy as np

from .data.store import Bar, Symbol

@dataclass(frozen=True)
class ChartData:
    dates: List[dt.date]
    open: np.ndarray
    high: np.ndarray
    low: np.ndarray
    close: np.ndarray
    volume: np.ndarray

    @classmethod
    def from_bars(cls, bars: Sequence[Bar]) -> "ChartData":
        def column(name: str) -> np.ndarray:
            return np.array([getattr(b, name) for b in bars], dtype=float)

        return cls([b.date for b in bars], column("open"), column("high"),
                   column("low"), column("close"), column("volume"))

    @property
    def hourly(self) -> bool:
        return bool(self.dates) and isinstance(self.dates[0], dt.datetime)

    def __len__(self) -> int:
        return len(self.dates)

    def clip(self, x0: float, x1: float) -> Tuple[int, int]:
        """横軸の範囲 x0〜x1 に少しでもかかる足の範囲 [start, stop) を返す。"""
        start = max(0, int(np.floor(x0 + 0.5)))
        stop = min(len(self), int(np.ceil(x1 - 0.5)) + 1)
        return start, max(start, stop)


def value_range(arrays: Sequence[np.ndarray], start: int, stop: int,
                margin: float = 0.05) -> Optional[Tuple[float, float]]:
    """見えている範囲の最小と最大に余白を付けて返す。値がなければ None。"""
    parts = [a[start:stop] for a in arrays]
    joined = np.concatenate(parts) if parts else np.array([])
    joined = joined[np.isfinite(joined)]
    if not len(joined):
        return None
    lo, hi = float(joined.min()), float(joined.max())
    pad = (hi - lo) * margin or abs(hi) * margin or 1.0
    return lo - pad, hi + pad


def date_ticks(dates: Sequence[dt.date], start: int, stop: int,
               max_ticks: int) -> List[Tuple[int, str]]:
    """見えている範囲に合う細かさで、日付の目盛り (足の番号, 文字) を返す。"""
    hours = ((lambda d: (d.toordinal(), d.hour), lambda d: f"{d.hour}時"),) \
        if len(dates) and isinstance(dates[0], dt.datetime) else ()
    rules = hours + (
        (lambda d: d.toordinal(), lambda d: f"{d.month}/{d.day}"),
        (lambda d: d.isocalendar()[:2], lambda d: f"{d.month}/{d.day}"),
        (lambda d: (d.year, d.month), lambda d: f"{d.year}/{d.month}"),
        (lambda d: (d.year, (d.month - 1) // 3), lambda d: f"{d.year}/{d.month}"),
        (lambda d: d.year, lambda d: f"{d.year}/{d.month}"),
        (lambda d: d.year // 5, lambda d: f"{d.year}/{d.month}"),
    )
    ticks: List[Tuple[int, str]] = []
    for key, label in rules:
        # 区切りが変わった最初の営業日に目盛りを置く
        ticks = [(i, label(dates[i])) for i in range(max(start, 1), stop)
                 if key(dates[i]) != key(dates[i - 1])]
        if len(ticks) <= max_ticks:
            break
    return ticks


def format_price(value: float, decimals: int) -> str:
    return f"{value:,.{decimals}f}"


def price_decimals(symbol: Symbol, last_close: float) -> int:
    if symbol.kind == "fx":
        return 3 if symbol.symbol.endswith("JPY=X") else 5
    # 株式分割の調整で端数が出るので、株も1桁は表示する
    return 1 if last_close >= 10 else 2


_HIRAGANA_TO_KATAKANA = {c: c + 0x60 for c in range(0x3041, 0x3097)}


def normalize_text(text: str) -> str:
    """全角・半角、大文字・小文字、ひらがな・カタカナの違いをなくす。"""
    return unicodedata.normalize("NFKC", text).casefold().translate(_HIRAGANA_TO_KATAKANA).strip()


def search_symbols(symbols: Sequence[Symbol], query: str) -> List[Symbol]:
    """コードか銘柄名に query を含む銘柄。前から一致するものを先に並べる。"""
    q = normalize_text(query)
    if not q:
        return list(symbols)
    hits = []
    for i, s in enumerate(symbols):
        code, name = normalize_text(s.code), normalize_text(s.name)
        if q not in code and q not in name and q not in code.replace("/", ""):
            continue
        rank = 0 if code == q else 1 if code.startswith(q) else 2 if name.startswith(q) else 3
        hits.append((rank, i, s))
    return [s for _, _, s in sorted(hits, key=lambda h: h[:2])]


PERIODS = ("1日", "5日", "1ヶ月", "3ヶ月", "6ヶ月", "年初来", "1年", "5年", "すべて")


def period_bars(dates: Sequence[dt.date], name: str) -> int:
    """期間ボタンで表示する本数。最新の足から数える。"""
    if not dates:
        return 0
    last = dates[-1]
    hourly = isinstance(last, dt.datetime)
    if name in ("1日", "5日"):
        days = int(name[:-1])
        if hourly:
            recent = sorted({d.date() for d in dates[-24 * days - 24:]})[-days:]
            return sum(d.date() >= recent[0] for d in dates[-24 * days - 24:])
        return min(days, len(dates))
    if name == "すべて":
        return len(dates)
    if name == "年初来":
        start = dt.date(last.year, 1, 1)
    else:
        months = {"1ヶ月": 1, "3ヶ月": 3, "6ヶ月": 6, "1年": 12, "5年": 60}[name]
        y, m = divmod(last.year * 12 + last.month - 1 - months, 12)
        start = dt.date(y, m + 1, min(last.day, 28)) + dt.timedelta(days=1)
    return len(dates) - bisect.bisect_left(dates, dt.datetime.combine(start, dt.time()) if hourly else start)
