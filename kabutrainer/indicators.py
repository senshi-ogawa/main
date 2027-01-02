"""インジケータ（テクニカル指標）の計算と、インジケータの一覧。画面 (Qt) には依存しない。

インジケータは1つずつ Spec として登録する。後から増やすときは SPECS に足す。
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .chart_data import ChartData

OVERLAY = "overlay"  # チャートに重ねる
PANE = "pane"        # サブ枠


def _rolling(values: np.ndarray, period: int, func) -> np.ndarray:
    out = np.full(len(values), np.nan)
    if len(values) >= period:
        out[period - 1:] = func(sliding_window_view(values, period), axis=1)
    return out


def sma(values: np.ndarray, period: int) -> np.ndarray:
    return _rolling(values, period, np.mean)


def _smooth(values: np.ndarray, period: int, alpha: float) -> np.ndarray:
    """最初の period 本の平均を初期値にして、指数的にならす。先頭の NaN は飛ばす。"""
    out = np.full(len(values), np.nan)
    finite = np.flatnonzero(np.isfinite(values))
    if not len(finite) or len(values) - finite[0] < period:
        return out
    i = finite[0] + period - 1
    out[i] = values[finite[0]:i + 1].mean()
    for j in range(i + 1, len(values)):
        out[j] = out[j - 1] + alpha * (values[j] - out[j - 1])
    return out


def ema(values: np.ndarray, period: int) -> np.ndarray:
    return _smooth(values, period, 2.0 / (period + 1))


def wma(values: np.ndarray, period: int) -> np.ndarray:
    weights = np.arange(1, period + 1, dtype=float)
    return _rolling(values, period, lambda w, axis: w @ weights / weights.sum())


def bollinger(close: np.ndarray, period: int, sigma: float):
    middle = sma(close, period)
    width = sigma * _rolling(close, period, np.std)
    return middle, middle + width, middle - width


def parabolic_sar(high: np.ndarray, low: np.ndarray, step: float, maximum: float) -> np.ndarray:
    n = len(high)
    out = np.full(n, np.nan)
    if n < 2:
        return out
    rising = high[1] + low[1] >= high[0] + low[0]
    sar = low[0] if rising else high[0]
    extreme = high[0] if rising else low[0]
    af = step
    for i in range(1, n):
        sar += af * (extreme - sar)
        prev = slice(max(0, i - 2), i)
        sar = min(sar, low[prev].min()) if rising else max(sar, high[prev].max())
        if (rising and low[i] < sar) or (not rising and high[i] > sar):  # 反転
            rising = not rising
            sar, extreme, af = extreme, high[i] if rising else low[i], step
        elif (rising and high[i] > extreme) or (not rising and low[i] < extreme):
            extreme = high[i] if rising else low[i]
            af = min(af + step, maximum)
        out[i] = sar
    return out


def _midpoint(high: np.ndarray, low: np.ndarray, period: int) -> np.ndarray:
    return (_rolling(high, period, np.max) + _rolling(low, period, np.min)) / 2


def ichimoku(high, low, close, tenkan: int, kijun: int, senkou: int):
    """転換線、基準線、先行スパンA・B、遅行スパン。

    ずらす本数は「当日を含めて kijun 本目」なので kijun - 1。
    先行スパンは最新の足より先まで伸びるので、長さが shift だけ長い。
    """
    shift = kijun - 1
    t, k = _midpoint(high, low, tenkan), _midpoint(high, low, kijun)
    gap = np.full(shift, np.nan)
    span_a = np.concatenate([gap, (t + k) / 2])
    span_b = np.concatenate([gap, _midpoint(high, low, senkou)])
    chikou = np.full(len(close), np.nan)
    if len(close) > shift:
        chikou[:len(close) - shift] = close[shift:]
    return t, k, span_a, span_b, chikou


def rsi(close: np.ndarray, period: int) -> np.ndarray:
    diff = np.diff(close, prepend=np.nan)
    up = np.where(np.isnan(diff), np.nan, np.maximum(diff, 0))
    down = np.where(np.isnan(diff), np.nan, np.maximum(-diff, 0))
    gain, loss = _smooth(up, period, 1 / period), _smooth(down, period, 1 / period)
    total = gain + loss
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(total == 0, 50.0, 100 * gain / total)


def macd(close: np.ndarray, fast: int, slow: int, signal: int):
    line = ema(close, fast) - ema(close, slow)
    sig = ema(line, signal)
    return line, sig, line - sig


def stochastics(high, low, close, period: int, smooth: int, d_period: int):
    top, bottom = _rolling(high, period, np.max), _rolling(low, period, np.min)
    with np.errstate(invalid="ignore", divide="ignore"):
        raw = np.where(top == bottom, 50.0, 100 * (close - bottom) / (top - bottom))
    raw[np.isnan(top)] = np.nan
    k = sma(raw, smooth)
    return k, sma(k, d_period)


def atr(high: np.ndarray, low: np.ndarray, close: np.ndarray, period: int) -> np.ndarray:
    """1日の平均の値幅。前の日の終値との差も値幅に入れる。"""
    before = np.concatenate([close[:1], close[:-1]])
    return sma(np.maximum(high, before) - np.minimum(low, before), period)


ZIGZAG_PERCENT = 5.0  # ジグザグの標準の値幅 (%)。StockCharts などの一般的な初期値


@dataclass(frozen=True)
class Turn:
    bar: int      # 頂点の足
    price: float  # 山はその足の高値、谷はその足の安値
    kind: int     # 山 1 / 谷 -1
    found: int    # 頂点と決まった足。この足の安値 (高値) で、反対へ percent% 以上動いた


def zigzag_turns(high: np.ndarray, low: np.ndarray, percent: float = ZIGZAG_PERCENT):
    """一般的なジグザグの頂点。(決まった頂点の一覧, まだ決まっていない最後の頂点)。

    ローソク足では高値と安値を使う (StockCharts の定義)。
    - 山の後に、より高い高値が出たら、山をそこへ移す。
    - 山から percent% 以上安い安値が出たら、山が決まり、その安値が次の谷の候補になる。
    - 同じ足で両方が起きたら、今の向きを優先して山を移す。谷も上下を逆にして同じ。
    最後の頂点は、後の値動きで動くので未確定として返す。どの頂点も、その日までの株価だけで決まる。
    """
    rate = percent / 100.0
    out: List[Turn] = []
    way = 0  # 0: まだ向きがない、1: 山を探している (上げの波)、-1: 谷を探している
    top = bottom = None
    top_i = bottom_i = 0
    for i in range(len(high)):
        h, l = float(high[i]), float(low[i])
        if not (np.isfinite(h) and np.isfinite(l)) or h <= 0 or l <= 0:
            continue
        if way >= 0 and (top is None or h > top):
            top, top_i = h, i
        if way <= 0 and (bottom is None or l < bottom):
            bottom, bottom_i = l, i
        if way >= 0 and top_i < i and l <= top * (1 - rate):
            out.append(Turn(top_i, top, 1, i))
            way, bottom, bottom_i = -1, l, i
        elif way <= 0 and bottom_i < i and h >= bottom * (1 + rate):
            out.append(Turn(bottom_i, bottom, -1, i))
            way, top, top_i = 1, h, i
    pending = (Turn(top_i, top, 1, -1) if way > 0 else Turn(bottom_i, bottom, -1, -1) if way < 0 else None)
    return out, pending


def _between(n: int, points: Sequence[Turn]) -> np.ndarray:
    """points の山と谷を直線で結んだ値。結ばない足は NaN。"""
    out = np.full(n, np.nan)
    for a, b in zip(points, points[1:]):
        out[a.bar:b.bar + 1] = np.linspace(a.price, b.price, b.bar - a.bar + 1)
    if len(points) == 1:
        out[points[0].bar] = points[0].price
    return out


def zigzag(data: ChartData, percent: float):
    """チャートに描く2本: 決まった波と、まだ決まっていない最後の波。"""
    turns, pending = zigzag_turns(data.high, data.low, percent)
    done = _between(len(data), turns)
    open_leg = _between(len(data), turns[-1:] + [pending]) if turns and pending else np.full(len(data), np.nan)
    return done, open_leg


@dataclass(frozen=True)
class Param:
    key: str
    label: str
    default: float
    minimum: float
    maximum: float
    decimals: int = 0


@dataclass(frozen=True)
class Line:
    label: str
    color: str
    width: float = 1.5
    style: str = "line"  # line / dash / dots / bars


@dataclass(frozen=True)
class Spec:
    key: str
    label: str
    place: str
    params: Tuple[Param, ...]
    lines: Tuple[Line, ...]
    compute: Callable[[ChartData, Dict[str, float]], Sequence[np.ndarray]]
    title: Callable[[Dict[str, float]], str]


def _period(default: int, key: str = "period", label: str = "期間") -> Param:
    return Param(key, label, default, 1, 500)


def _n(p: Dict[str, float], key: str = "period") -> int:
    return int(p[key])


def _ma_spec(key: str, label: str, short: str, func) -> Spec:
    return Spec(key, label, OVERLAY, (_period(25),), (Line("値", "#e08a00"),),
                lambda d, p: [func(d.close, _n(p))],
                lambda p: f"{short} {_n(p)}")


SPECS: Dict[str, Spec] = {s.key: s for s in (
    _ma_spec("sma", "移動平均線（SMA）", "移動平均", sma),
    _ma_spec("ema", "指数平滑移動平均線（EMA）", "指数平均", ema),
    _ma_spec("wma", "加重移動平均線（WMA）", "加重平均", wma),
    Spec("bb", "ボリンジャーバンド", OVERLAY,
         (_period(20), Param("sigma", "σ", 2.0, 0.5, 5.0, 1)),
         (Line("中心線", "#777777", 1.0), Line("上の線", "#2a7f9e", 1.0), Line("下の線", "#2a7f9e", 1.0)),
         lambda d, p: bollinger(d.close, _n(p), p["sigma"]),
         lambda p: f"ボリンジャーバンド（{_n(p)}・{p['sigma']:g}σ）"),
    Spec("sar", "パラボリックSAR", OVERLAY,
         (Param("step", "加速因数", 0.02, 0.001, 0.5, 3), Param("max", "上限", 0.2, 0.01, 1.0, 2)),
         (Line("SAR", "#b0306a", 3.0, "dots"),),
         lambda d, p: [parabolic_sar(d.high, d.low, p["step"], p["max"])],
         lambda p: f"パラボリックSAR（{p['step']:g}・{p['max']:g}）"),
    Spec("ichimoku", "一目均衡表", OVERLAY,
         (_period(9, "tenkan", "転換線"), _period(26, "kijun", "基準線"), _period(52, "senkou", "先行スパンB")),
         (Line("転換線", "#d6303a", 1.0), Line("基準線", "#1f6fc4", 1.0), Line("先行スパンA", "#2c9a57", 1.0),
          Line("先行スパンB", "#a0522d", 1.0), Line("遅行スパン", "#8a4fc0", 1.0)),
         lambda d, p: ichimoku(d.high, d.low, d.close, _n(p, "tenkan"), _n(p, "kijun"), _n(p, "senkou")),
         lambda p: f"一目均衡表（{_n(p, 'tenkan')}・{_n(p, 'kijun')}・{_n(p, 'senkou')}）"),
    Spec("zigzag", "ジグザグ（山と谷の折り返し）", OVERLAY,
         (Param("percent", "頂点から反対へ動いたら折り返しと見る値幅（%）", ZIGZAG_PERCENT, 0.1, 50.0, 1),),
         (Line("決まった波", "#d4006a", 2.0), Line("まだ決まっていない波", "#d4006a", 2.0, "dash")),
         lambda d, p: zigzag(d, p["percent"]),
         lambda p: f"ジグザグ（{p['percent']:g}%）"),
    Spec("volume", "出来高", PANE, (), (Line("出来高", "#9a9a9a", 1.0, "bars"),),
         lambda d, p: [d.volume], lambda p: "出来高"),
    Spec("rsi", "RSI", PANE, (_period(14),), (Line("RSI", "#8a4fc0"),),
         lambda d, p: [rsi(d.close, _n(p))], lambda p: f"RSI（{_n(p)}）"),
    Spec("macd", "MACD", PANE,
         (_period(12, "fast", "短期"), _period(26, "slow", "長期"), _period(9, "signal", "シグナル")),
         (Line("MACD", "#1f6fc4"), Line("シグナル", "#e08a00"), Line("差", "#b5b5b5", 1.0, "bars")),
         lambda d, p: macd(d.close, _n(p, "fast"), _n(p, "slow"), _n(p, "signal")),
         lambda p: f"MACD（{_n(p, 'fast')}・{_n(p, 'slow')}・{_n(p, 'signal')}）"),
    Spec("stoch", "ストキャスティクス", PANE,
         (_period(14), _period(3, "smooth", "平滑"), _period(3, "d", "%D")),
         (Line("%K", "#1f6fc4"), Line("%D", "#e08a00")),
         lambda d, p: stochastics(d.high, d.low, d.close, _n(p), _n(p, "smooth"), _n(p, "d")),
         lambda p: f"ストキャスティクス（{_n(p)}・{_n(p, 'smooth')}・{_n(p, 'd')}）"),
)}


@dataclass
class Indicator:
    """画面に出しているインジケータ1つ分の設定。"""

    key: str
    params: Dict[str, float]
    colors: List[str]
    widths: List[float]

    @property
    def spec(self) -> Spec:
        return SPECS[self.key]

    @property
    def title(self) -> str:
        return self.spec.title(self.params)

    @classmethod
    def new(cls, key: str, **params) -> "Indicator":
        spec = SPECS[key]
        values = {p.key: p.default for p in spec.params}
        values.update(params)
        return cls(key, values, [l.color for l in spec.lines], [l.width for l in spec.lines])

    def to_dict(self) -> dict:
        return {"key": self.key, "params": self.params, "colors": self.colors, "widths": self.widths}

    @classmethod
    def from_dict(cls, d: dict) -> "Indicator":
        base = cls.new(d["key"])
        base.params.update({k: float(v) for k, v in d.get("params", {}).items() if k in base.params})
        for name in ("colors", "widths"):
            saved = d.get(name, [])
            if len(saved) == len(getattr(base, name)):
                setattr(base, name, list(saved))
        return base


# 画面での並べ方: (まとまりの名前, 説明, インジケータ)
GROUPS = (
    ("トレンド系", "流れの向きや強さを見るインジケータです。ローソク足に重なります。", ("sma", "ema", "wma", "bb", "sar", "ichimoku", "zigzag")),
    ("オシレーター系", "買われすぎ、売られすぎや、勢いの変化を見るインジケータです。チャートの下に出ます。", ("rsi", "macd", "stoch")),
    ("出来高系", "売買された株数を見るインジケータです。チャートの下に出ます。", ("volume",)),
)

AVERAGES = ("sma", "ema", "wma")  # 移動平均線は合わせて MAX_AVERAGES 本まで
MAX_AVERAGES = 10
AVERAGE_COLORS = ("#e08a00", "#2c9a57", "#8a4fc0", "#d6303a", "#1f6fc4",
                  "#008b8b", "#a0522d", "#c71585", "#556b2f", "#444444")


AVERAGE_PERIODS = (5, 25, 75, 10, 50, 100, 200, 20, 150, 300)


def averages(items: Sequence[Indicator]) -> List[Indicator]:
    return [i for i in items if i.key in AVERAGES]


def new_average(items: Sequence[Indicator], key: str) -> Optional[Indicator]:
    """items にまだない日数と色の移動平均線。上限の本数に達していれば None。"""
    lines = averages(items)
    if len(lines) >= MAX_AVERAGES:
        return None
    periods = {int(i.params["period"]) for i in lines}
    colors = {i.colors[0] for i in lines}
    new = Indicator.new(key, period=next((p for p in AVERAGE_PERIODS if p not in periods), 25))
    new.colors = [next((c for c in AVERAGE_COLORS if c not in colors), new.colors[0])]
    return new


def defaults() -> List[Indicator]:
    out = [Indicator.new("sma", period=n) for n in (5, 25, 75)]
    for ind, color in zip(out, ("#e08a00", "#2c9a57", "#8a4fc0")):
        ind.colors = [color]
    return out + [Indicator.new("zigzag"), Indicator.new("volume")]
