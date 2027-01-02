"""取引ルール（自由記述と条件式）と、取引のコツ帳。画面 (Qt) には依存しない。

条件式のルールは「判断した日の終値まで」の値で判定する。結果は保存せず毎回計算するので、
ルールを変えると、取引開始日からの全日が新しいルールで評価し直される。
"""
from __future__ import annotations

import json
import math
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import numpy as np

from . import indicators as ind
from . import stall
from .chart_data import ChartData

OK, NG = "ルール内", "ルール外"

# 種類: (表示, 条件を使うか)
KINDS = {
    "buy_only": ("買ってよいのは次のときだけ", True),
    "no_buy": ("次のときは買わない", True),
    "sell_only": ("売ってよいのは次のときだけ", True),
    "no_sell": ("次のときは売らない", True),
    "must_sell": ("次のときは売る（買いの保有がある場合）", True),
    "must_buy": ("次のときは買い戻す（売り建てがある場合）", True),
    "max_buy": ("1回の買いは現金の何%まで", False),
}
# 比べるもの: (表示, 数値の欄の意味, 初期値)。意味が空なら数値は使わない
OPERANDS = {
    "close": ("終値", "", 0), "open": ("始値", "", 0), "high": ("高値", "", 0),
    "low": ("安値", "", 0), "volume": ("出来高", "", 0),
    "sma": ("移動平均線 SMA", "日", 25), "ema": ("指数平滑移動平均 EMA", "日", 25),
    "wma": ("加重移動平均 WMA", "日", 25),
    "bb_upper": ("ボリンジャー上（2σ）", "日", 20), "bb_lower": ("ボリンジャー下（2σ）", "日", 20),
    "sar": ("パラボリックSAR", "", 0),
    "tenkan": ("一目の転換線", "", 0), "kijun": ("一目の基準線", "", 0),
    "rsi": ("RSI", "日", 14), "macd": ("MACD", "", 0), "signal": ("MACDシグナル", "", 0),
    "stoch_k": ("ストキャス %K", "日", 14), "stoch_d": ("ストキャス %D", "日", 14),
    "stall_high": ("もみ合いの上限", "", 0), "stall_low": ("もみ合いの下限", "", 0),
    "loss": ("含み損（%）", "", 0), "gain": ("含み益（%）", "", 0),
    "number": ("数値", "値", 70),
}
MAX_DAYS = 5000     # 日数の欄の上限（約20年）
STALL = ("stall_high", "stall_low")  # 停滞していない日は値がなく、条件は成り立たない
OPS = {"gt": "より大きい", "ge": "以上", "lt": "より小さい", "le": "以下",
       "cross_up": "を上に抜けた", "cross_down": "を下に抜けた"}
THEMES = ["エントリー", "損切り", "利益確定", "資金管理", "心構え", "その他"]


# 手法の型の6段階。4 と 6 は、持っている分を全部
STEPS = ("買う", "売りで守る", "売りを主に", "買い戻す", "買い増す", "全部売る")
ALL_STEPS = (4, 6)
METHOD_OPERANDS = {**OPERANDS, "total": ("全体の損益（円）", "", 0)}


def _check(ok: bool) -> None:
    if not ok:
        raise ValueError("取引ルールか手法の形式が違います。")


def _number(value) -> bool:
    return type(value) in (int, float) and math.isfinite(value)


def _new_id() -> str:
    return uuid.uuid4().hex


@dataclass
class Rule:
    kind: str
    left: str = "close"
    left_n: float = 0
    op: str = "gt"
    right: str = "number"
    right_n: float = 0     # 比べる相手の日数、または数値。max_buy では上限の%
    enabled: bool = True
    id: str = field(default_factory=_new_id)

    @property
    def text(self) -> str:
        if self.kind == "max_buy":
            return f"1回の買いは現金の{self.right_n:g}%まで"
        cond = f"{_name(self.left, self.left_n)} が {_name(self.right, self.right_n)} {OPS[self.op]}"
        return f"{KINDS[self.kind][0]}：{cond}"


def _name(key: str, n: float) -> str:
    label, unit, _ = METHOD_OPERANDS[key]
    if key == "number":
        return f"{n:g}"
    return f"{label} {n:g}日" if unit else label


@dataclass
class Note:
    theme: str
    title: str = ""
    body: str = ""
    id: str = field(default_factory=_new_id)


@dataclass
class Signal:
    """手法の段階に進む合図。"""

    left: str = "close"
    left_n: float = 0
    op: str = "gt"
    right: str = "sma"
    right_n: float = 5

    @property
    def text(self) -> str:
        return f"{_name(self.left, self.left_n)} が {_name(self.right, self.right_n)} {OPS[self.op]}"


@dataclass
class Step:
    signal: Optional[Signal] = None     # None は自分で判断する
    units: int = 1                      # 単元の数。全部を動かす段階では使わない
    note: str = ""


@dataclass
class Method:
    """手法の型。steps は STEPS と同じ並び。"""

    name: str
    idea: str = ""
    steps: List[Step] = field(default_factory=lambda: [Step() for _ in STEPS])
    max_units: int = 3                  # 買いを持つ上限 (単元)
    stop_loss: float = 10               # 全体の損が入金額の何%でやめるか。0 は決めない
    id: str = field(default_factory=_new_id)

    @property
    def stop_text(self) -> str:
        return f"全体の損が入金額の{self.stop_loss:g}%以上"

    @classmethod
    def from_dict(cls, data: dict) -> "Method":
        _check(isinstance(data, dict) and isinstance(data.get("steps"), list) and isinstance(data.get("name"), str)
               and all(isinstance(s, dict) and _number(s.get("units", 1)) for s in data["steps"])
               and _number(data.get("max_units", 3)) and _number(data.get("stop_loss", 10)))
        steps = [Step(Signal(**s["signal"]) if s.get("signal") else None, int(s.get("units", 1)), str(s.get("note", "")))
                 for s in data["steps"]]
        _check(all(_number(s.signal.left_n) and _number(s.signal.right_n) for s in steps if s.signal))
        if len(steps) != len(STEPS) or any(
                s.signal and (s.signal.left not in METHOD_OPERANDS or s.signal.right not in METHOD_OPERANDS
                              or s.signal.op not in OPS) for s in steps):
            raise ValueError("手法の型の形式が違います。")
        return cls(**{**data, "steps": steps})

    def as_text(self) -> str:
        """AIにも読める文章。"""
        lines = [f"手法の名前: {self.name}"]
        if self.idea:
            lines.append(f"考え方: {self.idea}")
        for n, (name, step) in enumerate(zip(STEPS, self.steps), 1):
            size = "売りを全部" if n == 4 else "買いを全部" if n == 6 else f"{step.units}単元"
            when = f"{step.signal.text} とき" if step.signal else "自分で判断"
            lines.append(f"{n}. {name}（{size}）: {when}" + (f"。{step.note}" if step.note else ""))
        lines.append(f"買いを持つのは最大{self.max_units}単元まで")
        lines.append(f"やめる条件: {self.stop_text if self.stop_loss else '決めていない'}")
        return "\n".join(lines)


def sample_method() -> Method:
    """最初から入っている例。id は固定で、読み込みで重ならないようにする。"""
    close_above = lambda n: Signal("close", 0, "gt", "sma", n)
    return Method(
        "買いの損を売りで取り戻す（例）",
        "買った後に下がったら、買いを持ったまま売りを建てて守る。下げている間は売りを主にし、"
        "上がり始めたら売りを買い戻して買い増す。全体の損益がプラスになったら全部売る。",
        [Step(None, 1, "少ない数で試す"),
         Step(Signal("loss", 0, "ge", "number", 3), 1, "買いと同じ数で、損を固定する"),
         Step(Signal("close", 0, "lt", "sma", 5), 1, "反発すると損が増えるので、増やしすぎない"),
         Step(close_above(5), 1, "底を当てようとせず、合図を待つ"),
         Step(close_above(5), 1, "上がり始めてから足す"),
         Step(Signal("total", 0, "gt", "number", 0), 1, "欲張らずに、全体の利益で終える")],
        id="sample1")


@dataclass
class Rulebook:
    text: str = ""                                   # 自由記述のルール
    rules: List[Rule] = field(default_factory=list)  # 条件式のルール
    notes: List[Note] = field(default_factory=list)  # コツ帳
    methods: List[Method] = field(default_factory=lambda: [sample_method()])  # 手法の型
    method: str = "sample1"                          # 次の練習で使う型の id。空なら使わない

    def find_method(self, key: str) -> Optional[Method]:
        return next((m for m in self.methods if m.id == key), None)

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "Rulebook":
        rules = [Rule(**r) for r in data.get("rules", [])]
        if any(r.kind not in KINDS or r.left not in OPERANDS or r.right not in OPERANDS
               or r.op not in OPS or not _number(r.left_n) or not _number(r.right_n) for r in rules):
            raise ValueError("取引ルールの形式が違います。")
        book = cls(str(data.get("text", "")), rules, [Note(**n) for n in data.get("notes", [])])
        if "methods" in data:  # 前の版のファイルにはない
            book.methods = [Method.from_dict(m) for m in data["methods"]]
            book.method = str(data.get("method", ""))
        return book

    def merge(self, other: "Rulebook") -> None:
        """読み込んだファイルのうち、まだ無いルール、コツ、手法だけを足す。"""
        for mine, theirs in ((self.rules, other.rules), (self.notes, other.notes), (self.methods, other.methods)):
            have = {x.id for x in mine}
            mine.extend(x for x in theirs if x.id not in have)
        if not self.text.strip():
            self.text = other.text


def load_rulebook(path: Path) -> Rulebook:
    try:
        return Rulebook.from_dict(json.loads(path.read_text(encoding="utf-8")))
    except FileNotFoundError:
        return Rulebook()
    except (OSError, ValueError, TypeError, AttributeError, KeyError):
        path.replace(path.with_suffix(".broken"))  # 次の保存で消さないように残す
        return Rulebook()


def save_rulebook(path: Path, book: Rulebook) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(book.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(path)


def notes_text(notes: Sequence[Note]) -> str:
    """AIの参照資料にするためのテキスト。テーマごとにまとめる。"""
    themes = list(THEMES) + [n.theme for n in notes if n.theme not in THEMES]
    lines = ["# 取引のコツ帳"]
    for theme in dict.fromkeys(themes):
        group = [n for n in notes if n.theme == theme]
        if group:
            lines += ["", f"## {theme}"]
            for n in group:
                lines += ["", f"### {n.title or '（題なし）'}", n.body.strip()]
    return "\n".join(lines) + "\n"


class Series:
    """日足から、比べる値の列を必要になったときに計算する。"""

    def __init__(self, data: ChartData) -> None:
        self.data = data
        self.cache: Dict[tuple, np.ndarray] = {}

    def get(self, key: str, n: float) -> np.ndarray:
        if (key, n) not in self.cache:
            self.cache[key, n] = self._compute(key, n)
        return self.cache[key, n]

    def _compute(self, key: str, n: float) -> np.ndarray:
        d, p = self.data, min(MAX_DAYS, max(1, int(n)))
        if key in ("close", "open", "high", "low", "volume"):
            return np.asarray(getattr(d, key), dtype=float)
        if key == "number":
            return np.full(len(d), float(n))
        if key in ("sma", "ema", "wma"):
            return getattr(ind, key)(d.close, p)
        if key in ("bb_upper", "bb_lower"):
            return ind.bollinger(d.close, p, 2.0)[1 if key == "bb_upper" else 2]
        if key == "sar":
            return ind.parabolic_sar(d.high, d.low, 0.02, 0.2)
        if key in ("tenkan", "kijun"):
            return ind.ichimoku(d.high, d.low, d.close, 9, 26, 52)[0 if key == "tenkan" else 1]
        if key in STALL:
            return stall.levels(d)[1 if key == "stall_high" else 0]
        if key == "rsi":
            return ind.rsi(d.close, p)
        if key in ("macd", "signal"):
            return ind.macd(d.close, 12, 26, 9)[0 if key == "macd" else 1]
        return ind.stochastics(d.high, d.low, d.close, p, 3, 3)[0 if key == "stoch_k" else 1]


def condition(rule: Rule, series: Series, i: int, qty: int, avg: float) -> Optional[bool]:
    """i 日目の終値時点で条件が成り立つか。計算できなければ None。"""

    def value(key: str, n: float, at: int) -> float:
        if key in ("loss", "gain"):
            if not qty or not avg:
                return float("nan")
            pct = (series.data.close[at] / avg - 1) * 100 * (1 if qty > 0 else -1)
            return max(0.0, -pct if key == "loss" else pct)
        return float(series.get(key, n)[at])

    a, b = value(rule.left, rule.left_n, i), value(rule.right, rule.right_n, i)
    unknown = False if rule.left in STALL or rule.right in STALL else None
    if not np.isfinite(a) or not np.isfinite(b):
        return unknown
    if rule.op in ("cross_up", "cross_down"):
        if i == 0:
            return None
        a0, b0 = value(rule.left, rule.left_n, i - 1), value(rule.right, rule.right_n, i - 1)
        if not np.isfinite(a0) or not np.isfinite(b0):
            return unknown
        return (a0 <= b0 and a > b) if rule.op == "cross_up" else (a0 >= b0 and a < b)
    return bool({"gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b}[rule.op])


def violations(rules: Sequence[Rule], series: Series, i: int, order: int,
               long: tuple, short: tuple, cash: float, rate: float = 1.0,
               mode: str = "") -> List[str]:
    """i 日目の判断 order が破っているルールの文章。

    long と short は、判断した時点の買いと売り建ての (数量, 取得価格)。mode は注文の新規・決済。
    """
    out = []
    for rule in rules:
        if not rule.enabled:
            continue
        if rule.kind == "max_buy":
            amount = order * float(series.data.close[i]) * rate
            if order > 0 and mode != "close" and amount > max(cash, 0) * rule.right_n / 100:
                out.append(rule.text)
            continue
        if rule.kind == "must_sell":
            qty, avg = long
        elif rule.kind == "must_buy":
            qty, avg = -short[0], short[1]
        else:  # 含み損益は、買いがあれば買い、なければ売り建てで見る
            qty, avg = long if long[0] else (-short[0], short[1])
        met = condition(rule, series, i, qty, avg)
        if met is None:
            continue
        broken = {
            "buy_only": order > 0 and not met, "no_buy": order > 0 and met,
            "sell_only": order < 0 and not met, "no_sell": order < 0 and met,
            "must_sell": qty > 0 and met and not (order < 0 and mode != "open"),
            "must_buy": qty < 0 and met and not (order > 0 and mode != "open"),
        }[rule.kind]
        if broken:
            out.append(rule.text)
    return out
