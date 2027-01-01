"""株価の停滞（もみ合い）を見つけ、上限と下限の線を決める。画面 (Qt) には依存しない。

その日の終値までの値だけで決めるので、後から見ても、その日に出ていた線と変わらない。
"""
from __future__ import annotations

from typing import List, NamedTuple, Optional, Tuple

import numpy as np

from .chart_data import ChartData

DAYS = 12       # 停滞と見るのに必要な日数
WIDTH = 2.5     # 終値の高低の差が、1日の平均の値幅の何倍までか
DRIFT = 0.25    # 期間の初めと終わりの差が、高低の差のどこまでか。大きいと、ゆるい上げ下げ
MARGIN = 0.25   # 線に足す余裕。1日の平均の値幅に対する割合。わずかな行き過ぎを、抜けたと数えない
ATR_DAYS = 20


class Stall(NamedTuple):
    start: int      # 停滞の最初の足
    found: int      # 停滞とわかった足
    end: int        # 抜けた足。まだ続いていれば最後の足
    low: float      # 下限の線。終値がこれを下回ると、抜けたと見る
    high: float     # 上限の線
    broke: int      # +1 上に抜けた / -1 下に抜けた / 0 続いている


def average_range(data: ChartData) -> np.ndarray:
    """1日の値幅 (前日の終値からのすき間を含む) の平均。"""
    before = np.concatenate([data.open[:1], data.close[:-1]])
    true = np.maximum(data.high, before) - np.minimum(data.low, before)
    out = np.full(len(data), np.nan)
    if len(data) >= ATR_DAYS:
        total = np.cumsum(np.concatenate([[0.0], true]))
        out[ATR_DAYS - 1:] = (total[ATR_DAYS:] - total[:-ATR_DAYS]) / ATR_DAYS
    return out


def find(data: ChartData) -> List[Stall]:
    """停滞の一覧。古い順で、重ならない。"""
    close, n = data.close, len(data)
    if n < max(ATR_DAYS, DAYS):
        return []
    atr = average_range(data)
    windows = np.lib.stride_tricks.sliding_window_view(close, DAYS)
    low, high = np.full(n, np.nan), np.full(n, np.nan)
    low[DAYS - 1:], high[DAYS - 1:] = windows.min(axis=1), windows.max(axis=1)
    # 1日だけの動きに左右されないように、前半と後半の平均で、進んだ分を測る
    half = DAYS // 2
    drift = np.full(n, np.nan)
    drift[DAYS - 1:] = np.abs(windows[:, half:].mean(axis=1) - windows[:, :half].mean(axis=1))
    with np.errstate(invalid="ignore"):
        calm = (atr > 0) & (high - low <= WIDTH * atr) & (drift <= DRIFT * (high - low))
    out: List[Stall] = []
    i, free = DAYS - 1, 0  # free は、次の停滞に使える最初の足
    while i < n:
        if not calm[i] or i - DAYS + 1 < free:
            i += 1
            continue
        room = MARGIN * atr[i]
        bottom, top = low[i] - room, high[i] + room
        start = i - DAYS + 1
        while start > free and bottom <= close[start - 1] <= top:
            start -= 1
        beyond = np.flatnonzero((close[i + 1:] > top) | (close[i + 1:] < bottom))
        end = i + 1 + int(beyond[0]) if len(beyond) else n - 1
        broke = 0 if not len(beyond) else 1 if close[end] > top else -1
        out.append(Stall(start, i, end, float(bottom), float(top), broke))
        if not broke:
            break
        i = free = end
    return out


def levels(data: ChartData) -> Tuple[np.ndarray, np.ndarray]:
    """日ごとの (下限, 上限)。わかった日から抜けた日まで入り、ほかは nan。"""
    low, high = np.full(len(data), np.nan), np.full(len(data), np.nan)
    for s in find(data):
        low[s.found:s.end + 1], high[s.found:s.end + 1] = s.low, s.high
    return low, high


def current(data: ChartData) -> Optional[Stall]:
    """最後の足で続いている停滞か、最後の足で抜けた停滞。"""
    found = find(data)
    return found[-1] if found and found[-1].end == len(data) - 1 else None


def describe(s: Optional[Stall], decimals: int) -> str:
    """今の停滞についての説明。なければ空。"""
    if s is None:
        return ""
    lines = f"上限 {s.high:,.{decimals}f}、下限 {s.low:,.{decimals}f}"
    if not s.broke:
        return f"停滞中です（{s.end - s.start + 1}日目）。{lines}。終値がどちらかを抜けるまで、向きは決まっていません。"
    return f"今日、停滞を{'上' if s.broke > 0 else '下'}に抜けました（{lines}）。抜けた後に、線の中へ戻ることもあります。"
