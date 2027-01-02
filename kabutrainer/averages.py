"""分析と見通しに使う移動平均線。チャートに出ている線の期間と種類を、そのまま使う。画面 (Qt) には依存しない。"""
from __future__ import annotations

import math
from typing import List, NamedTuple, Sequence, Tuple

import numpy as np

from . import indicators as ind

_COMPUTE = {"sma": ind.sma, "ema": ind.ema, "wma": ind.wma}
_KIND = {"sma": "", "ema": "EMA ", "wma": "WMA "}


class Average(NamedTuple):
    key: str        # indicators.AVERAGES のどれか。空なら終値そのもの
    period: int

    @property
    def label(self) -> str:
        return f"{_KIND[self.key]}{self.period}日線" if self.key else "終値"

    def values(self, close: np.ndarray) -> np.ndarray:
        return _COMPUTE[self.key](close, self.period) if self.key else close.astype(float)

    @property
    def reach(self) -> int:
        """値を求めるのに要る本数。EMA は古い足の影響が残るので、長めに取る。"""
        return self.period * (5 if self.key == "ema" else 1)


Lines = Tuple[Average, ...]    # 短い順に2本か3本
STANDARD: Lines = (Average("sma", 5), Average("sma", 25), Average("sma", 75))
CLOSE = Average("", 1)


def pick(items: Sequence[ind.Indicator]) -> Lines:
    """チャートの移動平均線から、短い順に3本まで選ぶ。

    4本以上なら、一番短い線、一番長い線と、その中ほどの線。1本だけなら、終値とその線を比べる。1本もなければ STANDARD。
    """
    shown: List[Average] = []
    for i in ind.averages(items):
        line = Average(i.key, int(i.params["period"]))
        if line.period not in [x.period for x in shown]:      # 同じ期間の線どうしは、並びを比べられない
            shown.append(line)
    shown.sort(key=lambda x: x.period)
    if not shown:
        return STANDARD
    if len(shown) == 1:
        return CLOSE, shown[0]
    if len(shown) > 3:
        middle = math.sqrt(shown[0].period * shown[-1].period)
        shown = [shown[0], min(shown[1:-1], key=lambda x: abs(math.log(x.period / middle))), shown[-1]]
    return tuple(shown)


def describe(lines: Lines, items: Sequence[ind.Indicator]) -> str:
    """見通しに、どの線を使ったか。"""
    count = len(ind.averages(items))
    names = "・".join(x.label for x in lines if x.key)
    if not count:
        return f"移動平均線：{names}（チャートに線がないため、よく使われる期間）"
    return f"移動平均線：{names}（チャートの設定" + ("のうち、短い・中ほど・長い線）" if count > 3 and len(lines) == 3 else "）")
