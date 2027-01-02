"""条件で進める。「何もしない」で1本ずつ進め、選んだことが起きた足で止まる。画面 (Qt) には依存しない。

止まるかどうかは、進んだ足までの株価だけで決める。先の株価は見ない。
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import List, Sequence

import numpy as np

from . import drawings as dr
from . import indicators as ind
from .data.store import Bar


@dataclass
class Conditions:
    """どれかが起きたら止まる。most は、何も起きなくても止まる本数。"""

    fill: bool = True        # 予約注文が約定したか、約定せずに終わった
    touch: bool = True       # 描いた水平線か直線に、値段が触れた
    cross: bool = False      # 表示中の移動平均線どうしが交差した
    most: int = 60

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict) -> "Conditions":
        out = cls()
        for key, value in (d or {}).items():
            if key in ("fill", "touch", "cross"):
                setattr(out, key, bool(value))
            elif key == "most":
                try:
                    out.most = max(1, min(1000, int(value)))
                except (TypeError, ValueError):
                    pass
        return out

    @property
    def any(self) -> bool:
        return self.fill or self.touch or self.cross


def line_price(shape: dr.Shape, dates: Sequence, i: int):
    """足 i での、水平線か直線の値段。直線は右へ延ばして考える。引いた所より左なら None。"""
    if shape.kind == dr.HLINE:
        return shape.points[0][1]
    if shape.kind != dr.LINE:
        return None
    (x0, y0), (x1, y1) = sorted(shape.positions(dates))
    if x0 == x1 or i < x0:
        return None
    return y0 + (y1 - y0) * (i - x0) / (x1 - x0)


def touched(shapes: Sequence[dr.Shape], bars: Sequence[Bar]) -> List[str]:
    """最後の足が触れた線の名前。shapes は、最後の足までに描いてあった図形。"""
    if len(bars) < 2:
        return []
    dates = [b.date for b in bars]
    last = bars[-1]
    out = []
    for shape in shapes:
        if shape.kind not in (dr.HLINE, dr.LINE) or not shape.visible(dates[-2]):
            continue
        price = line_price(shape, dates, len(bars) - 1)
        if price is not None and last.low <= price <= last.high:
            out.append(f"{dr.KINDS[shape.kind]}（{price:,.5g}）")
    return out


def crossed(averages: Sequence[ind.Indicator], bars: Sequence[Bar]) -> List[str]:
    """最後の足で、上下が入れ替わった移動平均線の組。"""
    close = np.array([b.close for b in bars], dtype=float)
    lines = []
    for item in ind.averages(averages):
        values = item.spec.compute(_Closes(close), item.params)[0]
        if len(values) >= 2 and np.isfinite(values[-2:]).all():
            lines.append((item.title, values[-2], values[-1]))
    out = []
    for n, (name_a, a0, a1) in enumerate(lines):
        for name_b, b0, b1 in lines[n + 1:]:
            if (a0 - b0) * (a1 - b1) < 0 or (a0 != b0 and a1 == b1):
                out.append(f"{name_a}と{name_b}")
    return out


class _Closes:
    """移動平均線の計算に渡す、終値だけのデータ。"""

    def __init__(self, close: np.ndarray) -> None:
        self.close = close


def check(conditions: Conditions, filled: List[str], shapes: Sequence[dr.Shape],
          averages: Sequence[ind.Indicator], bars: Sequence[Bar]) -> str:
    """止まる理由。止まらなければ空。bars は進んだ足まで。filled はこの足で終わった予約注文の説明。"""
    reasons = []
    if conditions.fill and filled:
        reasons.append("予約注文: " + "、".join(filled))
    if conditions.touch:
        lines = touched(shapes, bars)
        if lines:
            reasons.append("線に触れました: " + "、".join(lines))
    if conditions.cross:
        pairs = crossed(averages, bars)
        if pairs:
            reasons.append("移動平均線が交差しました: " + "、".join(pairs))
    return "／".join(reasons)
