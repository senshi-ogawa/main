"""今後の見通しの核になる、今の「並び」と、近くの節目が過去にどうだったかを読む。画面 (Qt) には依存しない。

analysis は教科書の形が出たときだけ知らせるが、ここでは、ローソク足と移動平均線の今の並びを毎日必ず読む。
"""
from __future__ import annotations

from typing import List, Optional, Tuple

import numpy as np

from . import averages as av
from .analysis import AVERAGE, CANDLE, DOWN, FLAT, LEVEL, UP, Finding, zigzag
from .chart_data import ChartData

YEAR = 250
RISING, FALLING = "高値と安値を切り上げる足の並び", "高値と安値を切り下げる足の並び"
STRONG, WEAK, MIXED = "上げが優勢な足の並び", "下げが優勢な足の並び", "方向の定まらない足の並び"
FLOW, NEAR = "移動平均線の並び（大きな流れ", "移動平均線の並び（目先"   # 後に、線の名前が続く
ABOVE, BELOW = "上の節目", "下の節目"
NOW = (RISING, FALLING, STRONG, WEAK, MIXED, FLOW, NEAR)


def candles(d: ChartData) -> List[Finding]:
    """最後の5本の並び。"""
    last = len(d) - 1
    span = float((d.high[-5:] - d.low[-5:]).sum())
    if last < 5 or span <= 0:
        return []
    steps = np.sign(np.concatenate([np.diff(d.high[-3:]), np.diff(d.low[-3:])]))
    push = float(d.close[-1] - d.close[-6]) / span
    if abs(steps.sum()) == 4:
        side = UP if steps[0] > 0 else DOWN
        name, count, score = (RISING if side > 0 else FALLING), 3, 80
        text = f"3本続けて、高値も安値も{'上' if side > 0 else '下'}がっています。"
    elif abs(push) >= 0.25:
        side = UP if push > 0 else DOWN
        name, count, score = (STRONG if side > 0 else WEAK), 5, int(min(85, 55 + 60 * (abs(push) - 0.25)))
        text = f"この5本の値動きは、{'上' if side > 0 else '下'}げの方が大きくなっています。"
    else:
        side, name, count, score = FLAT, MIXED, 5, 60
        text = "この5本は上げと下げが打ち消し合っています。"
    low, high, start = float(d.low[-count:].min()), float(d.high[-count:].max()), last - count + 1
    box = [(start - 0.5, low), (start - 0.5, high), (last + 0.5, high), (last + 0.5, low), (start - 0.5, low)]
    return [Finding(CANDLE, name, score, side, text, "次の足が、最後の足の高値と安値のどちらを抜けるかを確認。", box)]


def averages(d: ChartData, chosen: av.Lines = av.STANDARD) -> List[Finding]:
    """移動平均線の並び。長い2本を大きな流れ、短い2本を目先と見る。2本だけなら、大きな流れだけを見る。"""
    last = len(d) - 1
    values = [x.values(d.close) for x in chosen]
    pairs = [(FLOW, len(chosen) - 2, "大きな流れ")] + ([(NEAR, 0, "目先の流れ")] if len(chosen) > 2 else [])
    out = []
    for name, n, what in pairs:
        short, long = values[n], values[n + 1]
        if last < 5 or not np.isfinite([short[last - 5], long[last - 5]]).all():
            continue
        side = int(np.sign(short[last] - long[last]))
        if not side:
            continue
        a, b, word = chosen[n].label, chosen[n + 1].label, "上" if side > 0 else "下"
        agree = sum(side * (m[last] - m[last - 5]) > 0 for m in (short, long))
        lines = [[(i, float(m[i])) for i in range(max(0, last - 20), last + 1) if np.isfinite(m[i])]
                 for m in (short, long)]
        out.append(Finding(AVERAGE, f"{name}：{a}と{b}）", 50 + 20 * agree, side,
                           f"{a}が{b}の{word}にあり、{what}は{word}向き。2本のうち{agree}本が同じ向きに進んでいます。",
                           "2本の線が近づいてこないかを確認。", [], lines))
    return out


def _visits(d: ChartData, level: float, side: int, width: float) -> Tuple[int, int]:
    """side の側から level に近づいて、(止まった回数, 抜けた回数)。下の節目は side=-1。"""
    near, close = (d.high, d.close) if side > 0 else (d.low, d.close)
    held = broke = 0
    testing = ready = False
    for reach, end in zip((side * (near - level)).tolist(), (side * (close - level)).tolist()):
        if not testing and ready and reach >= -width:
            testing = True
        if testing and end > width:
            broke, testing, ready = broke + 1, False, False
        elif end < -3 * width:          # はっきり離れて、初めて1回と数える
            held, testing, ready = held + testing, False, True
    return held, broke


def levels(d: ChartData) -> List[Finding]:
    """この1年の山と谷が集まる価格のうち、今の上と下で最も近いもの。過去にそこで止まったか、抜けたかを数える。"""
    d = ChartData(d.dates[-YEAR:], *(getattr(d, k)[-YEAR:] for k in ("open", "high", "low", "close", "volume"))) \
        if len(d) > YEAR else d
    if len(d) < 60:
        return []
    size = float((d.high[-20:] - d.low[-20:]).mean())
    if size <= 0:
        return []
    width, price, last = size * 0.5, float(d.close[-1]), len(d) - 1
    prices = sorted(v for _i, v, _k in zigzag(d.high, d.low, 3 * size)[:-1])
    groups: List[List[float]] = []
    for v in prices:
        if groups and v - groups[-1][0] <= 2 * width:
            groups[-1].append(v)
        else:
            groups.append([v])
    marks = [float(np.mean(g)) for g in groups if len(g) >= 2]
    out = []
    for side, name in ((1, ABOVE), (-1, BELOW)):
        ahead = [v for v in marks if side * (v - price) > 0]
        level: Optional[float] = min(ahead, key=lambda v: abs(v - price)) if ahead else None
        if level is None or abs(level - price) > 6 * size:
            continue
        held, broke = _visits(d, level, side, width)
        if held + broke < 2:
            continue
        what = "上" if side > 0 else "下"
        out.append(Finding(
            LEVEL, name, int(round((1 - abs(level - price) / (8 * size)) * (60 + 40 * max(held, broke) / (held + broke)))),
            -side if held > broke else side if broke > held else FLAT,
            f"{what}の節目 {level:,.5g} に、この1年で{held + broke}回近づき、{held}回止まって{broke}回抜けました。",
            f"終値で {level:,.5g} を{'超える' if side > 0 else '割る'}かを確認。", [], [[(0, level), (last, level)]]))
    return out


def read(d: ChartData, lines: av.Lines = av.STANDARD) -> List[Finding]:
    """最後の足での並びと節目。位置は d の何本目かで返す。"""
    found = candles(d) + averages(d, lines)
    shift = max(0, len(d) - YEAR)
    for f in levels(d):
        f.lines = [[(i + shift, v) for i, v in line] for line in f.lines]
        found.append(f)
    return found
