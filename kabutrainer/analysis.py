"""選んだ期間に、よく知られたテクニカル分析の手法のうち当てはまるもの・近いものを探す。

画面 (Qt) には依存しない。使うのは選んだ期間の最後の日までの株価だけで、それより先は見ない。
「近さ」は教科書の形との一致の度合いで、当たる確率ではない。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import List, Sequence, Tuple

import numpy as np

from . import averages as av
from . import indicators as ind
from .chart_data import ChartData
from .hourly import full, short as day_text

ANALYSIS_VERSION = 1   # 判定の式や基準を変えたら上げる (過去の成績の集計をやり直す目印)
UP, DOWN, FLAT = 1, -1, 0
FORM, TREND, AVERAGE, OSCILLATOR, CANDLE, LEVEL = (
    "チャートの形", "流れ", "移動平均・一目均衡表", "オシレーター・バンド", "ローソク足", "価格帯・出来高")
CATEGORIES = (FORM, TREND, AVERAGE, OSCILLATOR, CANDLE, LEVEL)
SHOW, MATCH = 50, 80   # 近さがこれ以上なら「近い」「あてはまる」
MIN_BARS = 5
FORM_BARS = 15         # チャートの形を調べるのに必要な本数
RECENT = 10            # ローソク足の形と線の交差は、期間の最後のこの本数だけを見る
NOTE = ("「近さ」は教科書の形とどれだけ似ているかで、当たる確率ではありません。"
        "一般的な見方を示す学習用のヒントで、投資の助言ではありません。")

Point = Tuple[int, float]


@dataclass
class Finding:
    category: str
    name: str
    score: int                # 近さ 0〜100
    direction: int            # 一般的な見方の向き
    reading: str              # 一般的な見方
    check: str                # 次に確かめるとよい点
    points: List[Point] = field(default_factory=list)   # チャートに描く折れ線
    lines: List[List[Point]] = field(default_factory=list)  # 補助線

    @property
    def grade(self) -> str:
        return "あてはまる" if self.score >= MATCH else "近い"


@dataclass
class Result:
    first: int
    last: int
    findings: List[Finding]
    notes: List[str]


def _score(x: float) -> int:
    return int(round(100 * min(1.0, max(0.0, x))))


def zigzag(high: np.ndarray, low: np.ndarray, threshold: float) -> List[Tuple[int, float, int]]:
    """threshold 以上の折り返しで区切った山 (+1) と谷 (-1)。最後の1つはまだ確定していない。"""
    out: List[Tuple[int, float, int]] = []
    hi = lo = 0
    side = 0
    for i in range(1, len(high)):
        if side >= 0 and high[i] > high[hi]:
            hi = i
        if side <= 0 and low[i] < low[lo]:
            lo = i
        if side >= 0 and i > hi and high[hi] - low[i] >= threshold:
            if side == 0 and lo < hi:
                out.append((lo, float(low[lo]), -1))
            out.append((hi, float(high[hi]), 1))
            side, lo = -1, i
        elif side <= 0 and i > lo and high[i] - low[lo] >= threshold:
            if side == 0 and hi < lo:
                out.append((hi, float(high[hi]), 1))
            out.append((lo, float(low[lo]), -1))
            side, hi = 1, i
    if side > 0:
        out.append((hi, float(high[hi]), 1))
    elif side < 0:
        out.append((lo, float(low[lo]), -1))
    return out


# --- チャートの形 ---

def _reversals(piv, close: np.ndarray, height: float) -> List[Finding]:
    """ダブル・トリプル・三尊。底の形は上下を裏返して同じ式で調べる。"""
    out: List[Finding] = []
    for s in (1, -1):
        top = s > 0
        p = [(i, s * v, s * k) for i, v, k in piv]
        end = s * float(close[-1])
        direction = DOWN if top else UP
        word = "割れ" if top else "超え"
        best = {}

        def add(name, shape, neck, last_peak, idx, neck_idx, reading):
            progress = min(1.0, max(0.0, (last_peak - end) / max(last_peak - neck, 1e-12)))
            score = _score(0.65 * shape + 0.35 * progress)
            done = end < neck
            level = s * neck
            check = (f"ネックライン（{level:,.5g}）を終値で{word}ています。戻って定着しないかを確認。" if done else
                     f"ネックライン（{level:,.5g}）をまだ終値で{word}ていないので未完成です。")
            f = Finding(FORM, name, score, direction, reading, check,
                        [(i, s * v) for i, v, _ in idx],
                        [[(neck_idx, level), (len(close) - 1, level)]])
            if name not in best or f.score >= best[name].score:
                best[name] = f

        for n in range(1, len(p) - 2):  # 山 谷 山。前に上げがあり、2つ目の山が確定している
            a, b, c = p[n:n + 3]
            if a[2] != 1 or p[n - 1][1] >= b[1] + 0.3 * (a[1] - b[1]):
                continue
            depth = min(a[1], c[1]) - b[1]
            if depth < 0.3 * height or c[0] - a[0] < 5:
                continue
            if max(v for _, v, _ in p) > max(a[1], c[1]) + 0.1 * height:
                continue
            add("ダブルトップ" if top else "ダブルボトム", 1 - abs(a[1] - c[1]) / depth / 0.5,
                b[1], c[1], p[n - 1:n + 3], b[0],
                "同じくらいの高値で2回止められた形で、上げの勢いが弱まったサインとされます。" if top else
                "同じくらいの安値で2回支えられた形で、下げ止まりのサインとされます。")
        for n in range(1, len(p) - 4):
            a, b, c, d, e = p[n:n + 5]
            if a[2] != 1 or p[n - 1][1] >= min(b[1], d[1]) + 0.3 * (a[1] - b[1]):
                continue
            neck = (b[1] + d[1]) / 2
            head, shoulder = c[1] - neck, (a[1] + e[1]) / 2 - neck
            if head < 0.3 * height or min(a[1], e[1]) <= max(b[1], d[1]):
                continue
            even = 1 - abs(a[1] - e[1]) / head / 0.6 - abs(b[1] - d[1]) / head / 1.2
            ratio = shoulder / head
            if c[1] > max(a[1], e[1]) and ratio < 0.9:
                fit = 1 - abs(ratio - 0.65) / 0.5
                add("三尊（ヘッド・アンド・ショルダー）" if top else "逆三尊", 0.6 * even + 0.4 * fit,
                    neck, e[1], p[n - 1:n + 5], b[0],
                    "真ん中の山が一番高い3つの山で、天井の代表的な形とされます。" if top else
                    "真ん中の谷が一番深い3つの谷で、底の代表的な形とされます。")
            elif 0.9 <= ratio <= 1.15:
                add("トリプルトップ" if top else "トリプルボトム", even,
                    neck, e[1], p[n - 1:n + 5], b[0],
                    "同じくらいの高値で3回止められた形で、上値の重さを示すとされます。" if top else
                    "同じくらいの安値で3回支えられた形で、底堅さを示すとされます。")
        out += best.values()
    return out


def _channels(piv, n: int, height: float) -> List[Finding]:
    """上値の線と下値の線の傾きから、ボックス・三角・ウェッジ・チャネルを見分ける。"""
    tops = [(i, v) for i, v, k in piv[:-1] if k > 0]
    bottoms = [(i, v) for i, v, k in piv[:-1] if k < 0]
    if len(tops) < 2 or len(bottoms) < 2 or len(tops) + len(bottoms) < 5:
        return []
    fits = [np.polyfit(*zip(*pts), 1) for pts in (tops, bottoms)]
    error = max(abs(np.polyval(f, i) - v) for f, pts in zip(fits, (tops, bottoms)) for i, v in pts)
    ends = [[float(np.polyval(f, x)) for x in (0, n - 1)] for f in fits]
    width0, width1 = ends[0][0] - ends[1][0], ends[0][1] - ends[1][1]
    if min(width0, width1) <= 0:
        return []
    up, low = ((e[1] - e[0]) / height for e in ends)
    flat = 0.25
    narrow = width1 / width0
    if abs(up) < flat and abs(low) < flat:
        kind = ("ボックス相場（レンジ）", FLAT, "一定の値幅の中を行き来する形で、抜けた方向に動きやすいとされます。")
    elif abs(up) < flat and low > 0:
        kind = ("上昇三角形（アセンディング・トライアングル）", UP, "上値は同じで安値が切り上がる形で、上に抜けやすいとされます。")
    elif abs(low) < flat and up < 0:
        kind = ("下降三角形（ディセンディング・トライアングル）", DOWN, "下値は同じで高値が切り下がる形で、下に抜けやすいとされます。")
    elif up < 0 < low:
        kind = ("三角もち合い（シンメトリカル・トライアングル）", FLAT, "値幅がだんだん狭くなる形で、抜けた方向に大きく動きやすいとされます。")
    elif low < 0 < up:
        kind = ("拡大形（ブロードニング）", FLAT, "値幅が広がっていく形で、売り買いが荒れている状態とされます。")
    elif up > 0:
        kind = ("上昇ウェッジ", DOWN, "上がりながら値幅が狭くなる形で、上げの勢いが弱まっているとされます。") if narrow < 0.6 else \
            ("上昇チャネル", UP, "高値と安値がそろって切り上がる、上昇の流れの形です。")
    else:
        kind = ("下降ウェッジ", UP, "下がりながら値幅が狭くなる形で、下げの勢いが弱まっているとされます。") if narrow < 0.6 else \
            ("下降チャネル", DOWN, "高値と安値がそろって切り下がる、下降の流れの形です。")
    lines = [[(0, e[0]), (n - 1, e[1])] for e in ends]
    return [Finding(FORM, kind[0], _score(1 - error / height / 0.35), kind[1], kind[2],
                    f"今の上の線は約{ends[0][1]:,.5g}、下の線は約{ends[1][1]:,.5g}。終値でどちらに抜けるかを確認。",
                    [], lines)]


def _saucer(close: np.ndarray, height: float) -> List[Finding]:
    n = len(close)
    x = np.linspace(-1, 1, n)
    a, b, c = np.polyfit(x, close, 2)
    fit = np.polyval((a, b, c), x)
    total = float(((close - close.mean()) ** 2).sum())
    if not total or not a or abs(-b / (2 * a)) > 0.4 or abs(a) < 0.4 * height:
        return []
    r2 = 1 - float(((close - fit) ** 2).sum()) / total
    bottom = a > 0
    points = [(int(i), float(fit[i])) for i in np.linspace(0, n - 1, min(n, 30)).astype(int)]
    return [Finding(
        FORM, "ソーサーボトム（なべ底）" if bottom else "ソーサートップ（丸天井）", _score(r2),
        UP if bottom else DOWN,
        "時間をかけて丸く底を作る形で、ゆっくりとした上げへの転換とされます。" if bottom else
        "時間をかけて丸く天井を作る形で、ゆっくりとした下げへの転換とされます。",
        "丸みの端の価格（左側の高値）を超えるかを確認。" if bottom else "丸みの端の価格（左側の安値）を割るかを確認。",
        points)]


def _trend(close: np.ndarray, height: float) -> List[Finding]:
    n = len(close)
    x = np.arange(n)
    slope, start = np.polyfit(x, close, 1)
    total = float(((close - close.mean()) ** 2).sum())
    r2 = 1 - float(((close - (start + slope * x)) ** 2).sum()) / total if total else 0.0
    move = slope * (n - 1)
    if abs(move) < 0.4 * height:
        return []
    up = move > 0
    return [Finding(TREND, "上昇トレンド" if up else "下降トレンド", _score(r2), UP if up else DOWN,
                    f"期間を通した傾きは約{move / close[0]:+.1%}。流れに沿った売買（順張り）が基本とされます。",
                    "直近の安値を割らないかを確認。" if up else "直近の高値を超えないかを確認。",
                    [(0, float(start)), (n - 1, float(start + move))])]


# 終値の連続上昇・下落。7・9・13・20日は「節目の目安」として語られるが、特別に転換しやすいという根拠はない
STREAK_MIN = 7
MILESTONES = {
    7: "短い日柄の目安としてよく挙げられる数です（はっきりした由来は確認できません）",
    9: "一目均衡表の基本数値の一つで、転換線は9日間の高値と安値の中間です",
    13: "フィボナッチ数列（1, 2, 3, 5, 8, 13, 21…）の数で、日柄の目安に使われます",
    20: "およそ1か月の営業日数で、20日移動平均線やボリンジャーバンドの期間です",
}
# 取得済みの日本株 約3,100銘柄（1996〜2026年）で数えた、連続N日目から5日以内に
# ふだんの値動きの2倍以上の逆行が出た割合。キーは「この日数以上」。None はふだんの日。
STREAK_COUNTED = {
    UP: {None: 22, 7: 27, 9: 29, 10: 30, 13: 34},
    DOWN: {None: 24, 7: 34, 9: 36, 10: 38, 11: 41, 13: 35},
}


def streak_length(close: np.ndarray, last: int) -> Tuple[int, int]:
    """last 本目で終わる、終値の連続上昇 (UP) か連続下落 (DOWN) の日数。横ばいの日で途切れる。"""
    if last < 1:
        return 0, FLAT
    side = int(np.sign(close[last] - close[last - 1]))
    if side == FLAT:
        return 0, FLAT
    n, i = 0, last
    while i >= 1 and int(np.sign(close[i] - close[i - 1])) == side:
        n, i = n + 1, i - 1
    return n, side


def _streak(d: ChartData, first: int, last: int) -> List[Finding]:
    n, side = streak_length(d.close, last)
    if n < STREAK_MIN:
        return []
    word = "上昇" if side > 0 else "下落"
    mark = max(m for m in MILESTONES if m <= n)
    at = n in MILESTONES
    name = f"終値の連続{word} {n}日" + ("（節目の目安）" if at else "")
    why = (f"{n}日は、{MILESTONES[n]}。" if at else
           f"直前の節目の目安は{mark}日で、{MILESTONES[mark]}。")
    counted = STREAK_COUNTED[side]
    key = max((k for k in counted if k is not None and k <= n), default=None)
    move = "押し目" if side > 0 else "戻り"
    fact = ("ただし取得済みの日本株 約3,100銘柄で数えた結果、この日数だけが特別に転換しやすいという根拠は"
            f"ありませんでした。連続が長いほど、一時的な{move}はなだらかに増えます（5日以内に大きめの{move}が出た割合："
            f"ふだんの日{counted[None]}%、連続{key}日以上{counted[key]}%）。")
    if n >= 20:
        fact += "20日以上続いた例は20件未満で、数字では判断できません。"
    start = max(first, last - n)
    lo, hi = float(d.low[start:last + 1].min()), float(d.high[start:last + 1].max())
    box = [(start - 0.5, lo), (start - 0.5, hi), (last + 0.5, hi), (last + 0.5, lo), (start - 0.5, lo)]
    return [Finding(TREND, name, 55 + min(24, 3 * (n - STREAK_MIN)), -side, why + fact,
                    "この先数日で逆向きの動きが出るかを確認。日数だけで天井・底と決めつけないこと。", box)]


def _elliott(piv, close: np.ndarray) -> List[Finding]:
    """エリオット波動。折り返し（zigzag）を1通りに数え、今がどの波にいるかを見る。

    守る決まり：第2波は第1波の始まりを割らない、第3波は1・3・5波で最も短くない、第4波は第1波の高値（安値）に
    入り込まない。近さは、よく言われる比率（第2波は半分から6割ほど戻す、第3波は第1波の1.618倍ほど、
    第4波は4割ほど戻す）にどれだけ近いか。最後の折り返しはまだ確定していないので、数え方は後で変わることがある。
    """
    best, rank = None, None
    for s in (1, -1):        # 下げの波は、上下を裏返して同じ式で調べる
        up = s > 0
        p = [(i, s * v, s * k) for i, v, k in piv]
        word, back = ("上げ", "下げ") if up else ("下げ", "上げ")

        def legs(w):
            return [abs(w[k + 1][1] - w[k][1]) for k in range(len(w) - 1)]

        def near(x, goal, wide):
            return max(0.0, 1 - abs(x - goal) / wide)

        # 今いる波（最後の折り返し＝今の波の先端）ごとに、必要な折り返しの数
        for count in (9, 6, 5, 4, 3):
            if len(p) < count:
                continue
            w = p[-count:]
            if w[0][2] != -1:
                continue
            impulse = w[:6] if count >= 6 else w
            L = legs(impulse)
            if not all(L) or impulse[2][1] <= impulse[0][1]:        # 第2波が始まりを割った
                continue
            fit = [near(L[1] / L[0], 0.55, 0.45)]
            if count >= 4:
                if impulse[3][1] <= impulse[1][1]:
                    continue
                fit.append(near(L[2] / L[0], 1.618, 1.2))
            if count >= 5:
                if impulse[4][1] <= impulse[1][1]:                  # 第4波が第1波に入り込んだ
                    continue
                fit.append(near(L[3] / L[2], 0.382, 0.4))
            if count >= 6:
                if impulse[5][1] <= impulse[3][1] or L[2] < min(L[0], L[4]):   # 第3波が最も短い
                    continue
            if count == 9:                       # 5つの波の後の A-B-C。B は第5波の先端を超えない
                a, b = w[6], w[7]
                if not (b[1] < impulse[5][1] and w[8][1] < b[1] and a[1] < impulse[5][1]):
                    continue
            score = _score(0.55 + 0.45 * sum(fit) / len(fit))
            if count == 3:                       # 第2波だけでは、まだ形になっていない。よく言われる戻しの幅のときだけ
                if not 0.382 <= L[1] / L[0] <= 0.786:
                    continue
                score = min(score, 60)
            name, side, reading = {
                3: (f"エリオット波動（{word}の第2波）", s,
                    f"{word}の第1波の後の戻り（第2波）にいる数え方です。第1波の始まりを割らなければ、次は最も伸びやすい第3波とされます。"),
                4: (f"エリオット波動（{word}の第3波）", s,
                    f"{word}の第3波の途中にいる数え方です。第3波は最も長く強い波になりやすいとされます。"),
                5: (f"エリオット波動（{word}の第4波）", s,
                    f"{word}の第4波の戻りにいる数え方です。第1波の先端を割らなければ、最後の第5波が来やすいとされます。"),
                6: (f"エリオット波動（{word}の第5波）", -s,
                    f"{word}の5つの波がそろい、第5波の途中か終わりにいる数え方です。この後は3つの波の{back}（A-B-C）が来やすいとされます。"),
                9: (f"エリオット波動（{word}の後のC波）", s,
                    f"{word}の5つの波の後の、{back}の修正（A-B-C）の最後の波にいる数え方です。C波が終わると、元の流れに戻りやすいとされます。"),
            }[count]
            f = Finding(TREND, name, score, UP if side > 0 else DOWN, reading,
                        f"数え方は1通りではありません。{'第1波の始まり' if count <= 5 else '第5波の先端'}"
                        f"（{s * (w[0][1] if count <= 5 else impulse[5][1]):,.5g}）を{'割る' if up == (count <= 5) else '超える'}と、この数え方は崩れます。",
                        [(i, s * v) for i, v, _ in w])
            # 上げと下げの数え方は1つにしぼる。波を多く数えられたもの、次に近いものを選ぶ
            if rank is None or (count >= 4, f.score) > rank:
                best, rank = f, (count >= 4, f.score)
    return [best] if best else []


# --- 指標 ---

def _last_cross(a: np.ndarray, b: np.ndarray, first: int):
    """first 以降で a が b を最後に抜けた位置と向き。"""
    sign = np.sign(a - b)
    for i in range(len(a) - 1, max(first, 1) - 1, -1):
        if np.isfinite(sign[i]) and np.isfinite(sign[i - 1]) and sign[i] and sign[i - 1] != sign[i] \
                and sign[i - 1] * sign[i] <= 0:
            return i, int(sign[i])
    return None


def _recent(i: int, first: int, last: int) -> int:
    """期間の終わりに近い出来事ほど高くする (60〜100)。"""
    return _score(0.6 + 0.4 * (i - first) / max(1, last - first))


def _path(y: np.ndarray, start: int, last: int) -> List[Point]:
    """y のうち start から last までの線。チャートで場所を示すのに使う。"""
    return [(i, float(y[i])) for i in range(max(0, start), last + 1) if np.isfinite(y[i])]


def _averages(d: ChartData, first: int, last: int, lines: av.Lines) -> List[Finding]:
    """lines は、短い順に2本か3本。"""
    out = []
    c = d.close
    values = [x.values(c) for x in lines]
    for n in range(len(lines) - 1):
        short, long, label = values[n], values[n + 1], f"{lines[n].label}と{lines[n + 1].label}"
        hit = _last_cross(short, long, first)
        if hit:
            i, side = hit
            out.append(Finding(
                AVERAGE, (("ゴールデンクロス" if side > 0 else "デッドクロス") if lines[n].key else
                          f"移動平均線の{'上' if side > 0 else '下'}抜け") + f"（{label}）",
                _recent(i, first, last), side,
                f"{day_text(d.dates[i])} に短い線が長い線を{'上' if side > 0 else '下'}に抜けました。"
                f"{'上げ' if side > 0 else '下げ'}への転換の目安とされます。",
                "長い線の向きも同じか（逆向きなら、だましが多いとされます）。",
                [(k, float(short[k])) for k in range(max(first, i - 8), min(last, i + 8) + 1)
                 if np.isfinite(short[k])]))
    if len(lines) == 3 and np.isfinite(values[2][last]):
        v5, v25, v75 = (m[last] for m in values)
        extra = "" if lines == av.STANDARD else "、" + "・".join(x.label for x in lines)   # 成績の集計は STANDARD だけ
        for side in (1, -1):
            if side * v5 > side * v25 > side * v75:
                slopes = [side * (m[last] - m[max(0, last - 5)]) > 0 for m in values]
                out.append(Finding(
                    AVERAGE, f"パーフェクトオーダー（{'上昇' if side > 0 else '下降'}{extra}）",
                    _score(0.55 + 0.15 * sum(slopes)), side,
                    "短期・中期・長期の移動平均線が順番に並び、流れがそろっている状態とされます。",
                    f"3本のうち{sum(slopes)}本が同じ向きです。{lines[0].label}が{lines[1].label}に近づいてこないかを確認。",
                    [], [_path(m, last - 20, last) for m in values]))
    base, m25 = lines[1], values[1]
    v25 = m25[last]
    if np.isfinite(v25) and v25:
        gap = c[last] / v25 - 1
        past = (c[:last + 1] / m25[:last + 1] - 1)[-250:]
        past = past[np.isfinite(past)]
        if len(past) >= 60:
            rank = float((np.abs(past) < abs(gap)).mean())
            if rank >= 0.9:
                out.append(Finding(
                    AVERAGE, "移動平均線からの離れすぎ（乖離率" + ("）" if base == av.STANDARD[1] else f"、{base.label}）"), _score(rank), DOWN if gap > 0 else UP,
                    f"{base.label}から{gap:+.1%}離れ、この1年でも大きい方です。線に近づく動きが出やすいとされます。",
                    "強い流れの中では、離れたまま進むこともあります。",
                    [(last, float(c[last])), (last, float(v25))], [_path(m25, last - 20, last)]))
    t, k, span_a, span_b, _ = ind.ichimoku(d.high, d.low, c, 9, 26, 52)
    if last >= 25 and np.isfinite(span_b[last]) and np.isfinite(span_a[last]):
        cloud = sorted((span_a[last], span_b[last]))
        for side in (1, -1):
            hits = [side * t[last] > side * k[last],
                    c[last] > cloud[1] if side > 0 else c[last] < cloud[0],
                    side * c[last] > side * c[last - 25]]
            if sum(hits) >= 2 and hits[1]:
                out.append(Finding(
                    AVERAGE, f"一目均衡表の三役{'好転' if side > 0 else '逆転'}",
                    100 if all(hits) else 67, side,
                    f"転換線と基準線、雲、遅行スパンの3条件のうち{sum(hits)}つがそろっています。",
                    "3つそろうと、流れがはっきりしたサインとされます。",
                    [], [_path(t, last - 25, last), _path(k, last - 25, last)]))
    return out


GRANVILLE = "グランビルの法則"
# 法則そのものの定義。名前に添えて出す
GRANVILLE_RULES = {
    "買い①": "平均線が横ばいか上向きに変わり、価格が線を上に抜けたら買い",
    "買い②": "上向きの平均線を価格がいったん下回り、また上に戻ったら買い",
    "買い③": "上向きの平均線に価格が近づき、割らずにまた上がったら買い",
    "買い④": "下向きの平均線から価格が下に大きく離れたら、戻りを見て買い",
    "売り①": "平均線が横ばいか下向きに変わり、価格が線を下に抜けたら売り",
    "売り②": "下向きの平均線を価格がいったん上回り、また下に戻ったら売り",
    "売り③": "下向きの平均線に価格が近づき、超えずにまた下がったら売り",
    "売り④": "上向きの平均線から価格が上に大きく離れたら、下げを見て売り",
}
DEFINITION_COLOR = "#d00000"


def definition(name: str) -> str:
    """手法の名前に添える、かっこ書きの定義。「グランビルの法則 買い②（25日線）」なら買い②の定義。なければ空。"""
    if not name.startswith(GRANVILLE):
        return ""
    return next((f"（{text}）" for rule, text in GRANVILLE_RULES.items() if rule in name), "")


def definition_html(name: str) -> str:
    """definition を赤い太字にしたもの。"""
    text = definition(name)
    return f"<span style='color:{DEFINITION_COLOR}; font-weight:bold;'>{text}</span>" if text else ""


def _granville(d: ChartData, first: int, last: int, base: av.Average) -> List[Finding]:
    """グランビルの法則。中くらいの移動平均線（ふつうは25日線）の向きと、終値の位置から、買い4つ・売り4つを見る。

    ①線が横ばいか逆向きから向きを変えた後に、終値が線を抜けた。②線と同じ向きの中で、終値がいったん線の逆側に出て戻った。
    ③線と同じ向きの中で、終値が線に近づいたが抜けずに離れた。④線と逆向きに、終値が線から大きく離れた（戻りやすい）。
    """
    c, m = d.close, base.values(d.close)
    if last < 30 or not np.isfinite(m[last - 25:last + 1]).all():
        return []
    size = float(np.mean(d.high[last - 13:last + 1] - d.low[last - 13:last + 1]))
    if size <= 0:
        return []
    slope = (m[last] - m[last - 5]) / size            # 5本の傾きを、1日の値幅で割る
    before = (m[last - 10] - m[last - 20]) / size
    turn = 1 if slope > 0.3 else -1 if slope < -0.3 else 0
    side_now = int(np.sign(c[last] - m[last]))
    out = []
    label = base.label

    def add(rule: int, side: int, score: float, reading: str, check: str, start: int):
        mark = "①②③④"[rule - 1]
        out.append(Finding(AVERAGE, f"{GRANVILLE} {'買い' if side > 0 else '売り'}{mark}（{label}）", _score(score),
                           side, reading, check, _path(c, start, last), [_path(m, start, last)]))

    recent = max(first, last - 5)
    hit = _last_cross(c, m, recent)
    for s in (1, -1):
        w, ww = ("上", "下") if s > 0 else ("下", "上")
        if hit and hit[1] == s and s * slope >= 0 and s * before <= 0.3:          # ①
            add(1, s, 0.6 + 0.1 * min(4, abs(slope)), f"横ばいか{ww}向きだった{label}が{w}向きに変わるところで、終値が線を{w}に抜けました。"
                f"{'買い' if s > 0 else '売り'}の最初の合図とされます。", f"{label}の向きが{w}向きで続くかを確認。", hit[0] - 5)
        elif s * turn > 0 and side_now == s:
            crossed = [k for k in range(max(first, last - 8), last) if np.sign(c[k] - m[k]) == -s]
            if crossed and hit is not None and hit[1] == s:                        # ②
                add(2, s, 0.7 + 0.05 * min(4, abs(slope)), f"{w}向きの{label}を終値がいったん{ww}に抜け、また{w}に戻りました。"
                    f"{'押し目買い' if s > 0 else '戻り売り'}の合図とされます。", f"終値が{label}の{w}側にとどまるかを確認。", crossed[0] - 3)
            elif not crossed:
                gaps = s * (c[last - 8:last + 1] - m[last - 8:last + 1]) / size
                k = int(np.argmin(gaps))
                if gaps[k] < 0.7 and k < 8 and gaps[-1] > gaps[k] + 0.3:            # ③
                    add(3, s, 0.65 + 0.2 * (1 - max(0.0, gaps[k]) / 0.7), f"{w}向きの{label}に終値が近づきましたが、抜けずにまた離れました。"
                        f"{'押し目買い' if s > 0 else '戻り売り'}の合図とされます。", f"{label}を終値で抜けないかを確認。", last - 10)
    gap = (c[last] - m[last]) / size
    past = ((c - m) / size)[max(0, last - 250):last + 1]
    past = past[np.isfinite(past)]
    if len(past) >= 60 and turn and np.sign(gap) == turn:     # 線と同じ向きに、行きすぎた
        rank = float((np.abs(past) < abs(gap)).mean())
        if rank >= 0.85:                                                           # ④
            w = "上" if turn > 0 else "下"
            add(4, -turn, rank, f"{w}向きの{label}から、終値が{w}に大きく離れました。"
                f"線に近づく{'反落' if turn > 0 else '反発'}が出やすいとされます（流れに逆らうので短い売買向き）。",
                "流れそのものは変わっていないので、戻りきらずにそのまま進むこともあります。", last - 10)
    return out


def _oscillators(d: ChartData, first: int, last: int, piv, recent: int) -> List[Finding]:
    out = []
    c = d.close
    r = ind.rsi(c, 14)
    if np.isfinite(r[last]):
        v = float(r[last])
        if v >= 65 or v <= 35:
            high = v >= 65
            start = last  # 行きすぎが続いている間の足を示す
            while start > first and (r[start - 1] >= 65 if high else r[start - 1] <= 35):
                start -= 1
            out.append(Finding(
                OSCILLATOR, "RSIの買われすぎ" if high else "RSIの売られすぎ",
                _score(0.6 + ((v - 65) if high else (35 - v)) / 25), DOWN if high else UP,
                f"RSI(14)は{v:.0f}。70以上は買われすぎ、30以下は売られすぎの目安とされます。",
                "強い流れの中では、この状態が長く続くことがあります。", _path(c, start, last)))
    for kind in (1, -1):  # 価格と RSI の逆行 (ダイバージェンス)
        same = [(i + first, p) for i, p, k in piv if k == kind]
        if len(same) < 2:
            continue
        (i0, p0), (i1, p1) = same[-2:]
        if not (np.isfinite(r[i0]) and np.isfinite(r[i1])):
            continue
        gap = kind * (r[i0] - r[i1])
        if kind * (p1 - p0) > 0 and gap >= 3:
            out.append(Finding(
                OSCILLATOR, "弱気のダイバージェンス（RSI）" if kind > 0 else "強気のダイバージェンス（RSI）",
                _score(0.5 + gap / 24), -kind,
                f"価格は{'高値' if kind > 0 else '安値'}を更新したのに、RSIは{r[i0]:.0f}から{r[i1]:.0f}と"
                "ついてきていません。勢いの弱まりとされます。",
                "これだけでは時期が分からないので、価格の折り返しも確認。", [(i0, p0), (i1, p1)]))
    line, signal, _ = ind.macd(c, 12, 26, 9)
    hit = _last_cross(line, signal, recent)
    if hit:
        i, side = hit
        out.append(Finding(
            OSCILLATOR, f"MACDの{'買い' if side > 0 else '売り'}サイン（シグナルとの交差）",
            _recent(i, recent, last), side,
            f"{day_text(d.dates[i])} にMACDがシグナルを{'上' if side > 0 else '下'}に抜けました。",
            f"0より{'下' if line[i] < 0 else '上'}での交差です。"
            "買いは0より下、売りは0より上で出たものが重視されるとされます。",
            [(i, float(c[i]))]))
    middle, upper, lower = ind.bollinger(c, 20, 2.0)
    if np.isfinite(middle[last]):
        sigma = (upper[last] - middle[last]) / 2
        z = (c[last] - middle[last]) / sigma if sigma else 0.0
        width = (upper - lower) / middle
        past = width[max(0, last - 125):last + 1]
        past = past[np.isfinite(past)]
        if len(past) >= 60:
            tight = float((past > width[last]).mean())
            if tight >= 0.8:
                out.append(Finding(
                    OSCILLATOR, "ボリンジャーバンドのスクイーズ", _score(tight), FLAT,
                    "バンドの幅が約半年の中でも狭くなっています。次に大きく動く前の静けさとされます。",
                    "どちらに抜けるかは、この形だけでは分かりません。",
                    [], [_path(upper, last - 20, last), _path(lower, last - 20, last)]))
        zs = [(c[i] - middle[i]) / ((upper[i] - middle[i]) / 2)
                  for i in range(max(first, last - 4), last + 1) if upper[i] > middle[i]]
        for side in (1, -1):
            walk = sum(side * v >= 1 for v in zs)
            if len(zs) == 5 and walk >= 4:
                out.append(Finding(
                    OSCILLATOR, f"バンドウォーク（{'上昇' if side > 0 else '下降'}）", 75 + 5 * walk, side,
                    f"直近5日のうち{walk}日、1σの外側に沿って動いています。強い流れとされます。",
                    "1σの内側に戻ると、いったん一服とみられます。", _path(c, last - 4, last)))
            elif side * z >= 1.8:
                out.append(Finding(
                    OSCILLATOR, f"ボリンジャーバンドの{'上' if side > 0 else '下'}限に接近",
                    _score(0.7 + (abs(z) - 1.8)), -side,
                    f"終値は中心から{z:+.1f}σ。行きすぎとみて逆に動くという見方があります。",
                    "強い流れの始まりのこともあるので、バンドが広がっているかを確認。",
                    [(last, float(c[last]))], [_path(upper if side > 0 else lower, last - 20, last)]))
    return out


# --- ローソク足 ---

def _candles(d: ChartData, first: int, last: int) -> List[Finding]:
    o, h, l, c = d.open, d.high, d.low, d.close
    span = np.maximum(h - l, 1e-12)
    body = np.abs(c - o)
    found = {}

    def add(i, count, name, score, direction, reading, check):
        start = i - count + 1
        lo, hi = float(l[start:i + 1].min()), float(h[start:i + 1].max())
        box = [(start - 0.5, lo), (start - 0.5, hi), (i + 0.5, hi), (i + 0.5, lo), (start - 0.5, lo)]
        times = found[name][1] + 1 if name in found else 1
        found[name] = (Finding(CANDLE, name, score, direction, reading, check, box), times, i)

    for i in range(max(first, 1), last + 1):
        size = float(np.mean(span[max(0, i - 20):i])) or 1e-12      # 直前20日の平均の値幅
        before = i - 5
        trend = (c[i - 1] - c[before]) / size if before >= 0 else 0.0  # 直前の流れ
        up, prev_up = c[i] > o[i], c[i - 1] > o[i - 1]
        top, bottom = max(o[i], c[i]), min(o[i], c[i])
        upper, lower = h[i] - top, bottom - l[i]
        if body[i] >= 1.5 * size and body[i] >= 0.7 * span[i]:
            add(i, 1, "大陽線" if up else "大陰線", _score(0.6 + 0.2 * body[i] / size - 0.1), UP if up else DOWN,
                "普段より大きく一方向に動いた足で、勢いの強さを示すとされます。", "次の日も同じ向きに続くかを確認。")
        if body[i] <= 0.08 * span[i] and span[i] >= 0.7 * size:
            add(i, 1, "十字線", 85, -int(np.sign(trend)) if abs(trend) >= 1.5 else FLAT,
                "売りと買いが釣り合った足で、流れの変わり目に出やすいとされます。", "次の日にどちらへ動くかを確認。")
        if span[i] >= 0.8 * size and 0.08 * span[i] < body[i] <= 0.35 * span[i]:
            if lower >= 2 * body[i] and upper <= 0.15 * span[i] and abs(trend) >= 1:
                add(i, 1, "カラカサ（ハンマー）" if trend < 0 else "首つり線", 85, UP if trend < 0 else DOWN,
                    "長い下ひげの足です。" + ("下げた後に出ると、下げ止まりのサインとされます。" if trend < 0 else
                                     "上げた後に出ると、上げの終わりに注意とされます。"),
                    "次の日の足で確かめるのが基本とされます。")
            if upper >= 2 * body[i] and lower <= 0.15 * span[i] and abs(trend) >= 1:
                add(i, 1, "流れ星" if trend > 0 else "逆ハンマー（トンカチ）", 85, DOWN if trend > 0 else UP,
                    "長い上ひげの足です。" + ("上げた後に出ると、上値の重さを示すとされます。" if trend > 0 else
                                     "下げた後に出ると、反発の試しとされます。"),
                    "次の日の足で確かめるのが基本とされます。")
        ptop, pbottom = max(o[i - 1], c[i - 1]), min(o[i - 1], c[i - 1])
        if up != prev_up and body[i - 1] > 0.1 * size:
            if top >= ptop and bottom <= pbottom and body[i] >= 1.1 * body[i - 1] and body[i] >= 0.6 * size:
                add(i, 2, "陽の包み足" if up else "陰の包み足",
                    90 if (trend < 0) == up else 65, UP if up else DOWN,
                    "前の日の足を、反対向きの大きな足が包んだ形で、転換のサインとされます。",
                    "下げた後の陽、上げた後の陰で出たものが重視されます。")
            elif top <= ptop and bottom >= pbottom and body[i - 1] >= size and body[i] <= 0.5 * body[i - 1]:
                add(i, 2, "はらみ足", 80, UP if up else DOWN,
                    "大きな足の中に次の足が収まった形で、勢いが止まったサインとされます。", "どちらに抜けるかを確認。")
        if i - 2 >= first:
            a = i - 2
            long_a, small = body[a] >= 0.8 * size, body[i - 1] <= 0.4 * body[a]
            middle = (o[a] + c[a]) / 2
            if long_a and small and c[a] < o[a] and up and c[i] >= middle and ptop <= middle:
                add(i, 3, "明けの明星", 90 if ptop <= c[a] else 70, UP,
                    "大きな陰線、小さな足、大きな陽線と続く形で、底のサインとされます。", "下げが続いた後かどうかを確認。")
            if long_a and small and c[a] > o[a] and not up and c[i] <= middle and pbottom >= middle:
                add(i, 3, "宵の明星", 90 if pbottom >= c[a] else 70, DOWN,
                    "大きな陽線、小さな足、大きな陰線と続く形で、天井のサインとされます。", "上げが続いた後かどうかを確認。")
            three = range(a, i + 1)
            for side, name in ((1, "赤三兵"), (-1, "黒三兵（三羽烏）")):
                if all(side * (c[k] - o[k]) >= 0.4 * size for k in three) and \
                        all(side * (c[k] - c[k - 1]) > 0 for k in (i - 1, i)):
                    add(i, 3, name, 90, side, f"{'陽線' if side > 0 else '陰線'}が3本続けて"
                        f"{'上' if side > 0 else '下'}に伸びた形で、流れの始まりとされます。",
                        "安い所（高い所）から出たかどうかで、意味が変わるとされます。")
        for side in (1, -1):
            gap = l[i] - h[i - 1] if side > 0 else l[i - 1] - h[i]
            if gap >= 0.3 * size:
                filled = l[i:last + 1].min() <= h[i - 1] if side > 0 else h[i:last + 1].max() >= l[i - 1]
                add(i, 2, f"窓開け（{'上' if side > 0 else '下'}）", _score(0.65 + 0.2 * gap / size), side,
                    f"前の日の値幅と離れて始まりました。{'窓はもう埋まっています。' if filled else '窓はまだ埋まっていません。'}",
                    "窓は後で埋められることが多いという見方があります。")
    out = []
    for finding, times, i in found.values():
        finding.reading = f"{day_text(d.dates[i])}" + (f"（期間中{times}回、最後のもの）" if times > 1 else "") \
            + f"：{finding.reading}"
        finding.score = int(round(finding.score * (0.8 + 0.2 * (i - first) / max(1, last - first))))
        out.append(finding)
    return out


# --- 価格帯・出来高 ---

def _levels(d: ChartData, first: int, last: int, height: float) -> List[Finding]:
    out = []
    c = float(d.close[last])
    hi = first + int(np.argmax(d.high[first:last + 1]))
    lo = first + int(np.argmin(d.low[first:last + 1]))
    top, bottom = float(d.high[hi]), float(d.low[lo])
    rising = lo < hi
    back = ((top - c) if rising else (c - bottom)) / height
    ratio = min((0.382, 0.5, 0.618), key=lambda r: abs(r - back))
    if abs(ratio - back) <= 0.05 and hi != lo:
        level = top - ratio * height if rising else bottom + ratio * height
        out.append(Finding(
            LEVEL, f"フィボナッチ・リトレースメント {ratio:.1%}", _score(1 - abs(ratio - back) / 0.1),
            UP if rising else DOWN,
            f"{'上げ' if rising else '下げ'}幅の約{back:.0%}を{'下げて' if rising else '戻して'}います。"
            f"{'押し目' if rising else '戻り'}の目安とされる水準（{level:,.5g}）の近くです。",
            "この水準で止まるかを確認。", [(lo, bottom), (hi, top), (last, c)] if rising else
            [(hi, top), (lo, bottom), (last, c)], [[(first, level), (last, level)]]))
    if last >= 21:
        before = slice(last - 20, last)
        for side, level in ((1, float(d.high[before].max())), (-1, float(d.low[before].min()))):
            gap = side * (c - level) / height
            if gap > -0.05:
                broke = gap > 0
                out.append(Finding(
                    LEVEL, f"20日{'高値' if side > 0 else '安値'}{'の更新（ブレイクアウト）' if broke else 'に接近'}",
                    _score(0.85 + gap) if broke else _score(0.75 + 5 * gap), side,
                    f"直前20日の{'高値' if side > 0 else '安値'}（{level:,.5g}）を"
                    f"{'終値で抜けました' if broke else 'まだ抜けていませんが、近くにいます'}。流れに乗る手法の目安です。",
                    "出来高が増えているかを確認。", [], [[(last - 20, level), (last, level)]]))
    v = d.volume
    if v[first:last + 1].any() and last >= 25:
        ratios = [(float(v[i] / m), i) for i in range(max(first, 25), last + 1)
                  if (m := float(np.mean(v[i - 25:i]))) > 0]
        if ratios:
            ratio, i = max(ratios)
            if ratio >= 3:
                up = d.close[i] >= d.close[i - 1]
                out.append(Finding(
                    LEVEL, "出来高の急増", _score(0.4 + ratio / 12), UP if up else DOWN,
                    f"{day_text(d.dates[i])} の出来高は直前25日の平均の{ratio:.1f}倍で、価格は"
                    f"{'上がり' if up else '下がり'}ました。注目が集まった日です。",
                    "高値圏での急増は天井、安値圏での急増は底のサインとされることもあります。",
                    [(i, float(d.close[i]))]))
    return out


def analyze(data: ChartData, first: int, last: int, lines: av.Lines = av.STANDARD) -> Result:
    """data の first 本目から last 本目までを調べる。last より先のデータは使わない。lines は、見る移動平均線。"""
    first, last = max(0, first), min(last, len(data) - 1)
    d = ChartData(data.dates[:last + 1], *(getattr(data, k)[:last + 1]
                                          for k in ("open", "high", "low", "close", "volume")))
    notes: List[str] = []
    n = last - first + 1
    if n < MIN_BARS:
        return Result(first, last, [], [f"{MIN_BARS}本以上を選んでください（今は{n}本）。"])
    high, low, close = (x[first:] for x in (d.high, d.low, d.close))
    height = float(high.max() - low.min())
    if height <= 0:
        return Result(first, last, [], ["値動きがないため、調べられませんでした。"])
    piv = zigzag(high, low, max(0.2 * height, 1.5 * float(np.median(high - low))))
    found: List[Finding] = []
    if n >= FORM_BARS:
        # 三角形などは先の方ほど振れが小さいので、細かい折り返しまで拾う
        fine = zigzag(high, low, max(0.12 * height, 1.2 * float(np.median(high - low))))
        forms = _reversals(piv, close, height) + _channels(fine, n, height) + _saucer(close, height)
        for f in forms + _trend(close, height) + _elliott(fine, close):
            f.points = [(i + first, v) for i, v in f.points]
            f.lines = [[(i + first, v) for i, v in line] for line in f.lines]
            found.append(f)
    else:
        notes.append(f"チャートの形と流れは、{FORM_BARS}本以上を選ぶと調べます。")
    recent = max(first, last - RECENT + 1)
    if recent > first:
        notes.append(f"ローソク足の形と線の交差は、選んだ期間の最後の{RECENT}本だけを調べています。")
    found += _averages(d, recent, last, lines) + _oscillators(d, first, last, piv, recent)
    found += _granville(d, first, last, lines[1] if len(lines) > 1 else lines[0])
    bodies, spans = np.abs(close - d.open[first:]), high - low
    if float(np.median(bodies)) < 0.05 * float(np.median(spans)):
        notes.append("始値と終値がほぼ同じデータ（為替に多い）のため、ローソク足の形は調べていません。")
    else:
        found += _candles(d, recent, last)
    found += _levels(d, first, last, height) + _streak(d, first, last)
    found = [f for f in found if f.score >= SHOW]
    found.sort(key=lambda f: (CATEGORIES.index(f.category), -f.score))
    return Result(first, last, found, notes)


def summary(result: Result) -> str:
    up = sum(f.direction > 0 for f in result.findings)
    down = sum(f.direction < 0 for f in result.findings)
    if not result.findings:
        return "はっきり当てはまる手法は見つかりませんでした。"
    text = f"上向きとされるもの {up}、下向きとされるもの {down}、どちらでもないもの {len(result.findings) - up - down}"
    if up and down and min(up, down) * 2 >= max(up, down):
        text += "。見方が分かれています"
    return text + "。"


def as_text(result: Result, title: str, dates: Sequence, stats=None) -> str:
    """メモやAIに貼り付けるための文章。"""
    lines = [f"{title}　{full(dates[result.first])} 〜 {full(dates[result.last])}（{result.last - result.first + 1}本）の分析",
             summary(result)]
    for f in result.findings:
        arrow = {UP: "上向き", DOWN: "下向き", FLAT: "中立"}[f.direction]
        lines.append(f"- [{f.category}] {f.name}{definition(f.name)}（{f.grade} {f.score}%、{arrow}）：{f.reading} 確認点：{f.check}"
                     + (f" {stats.sentence(f)}" if stats else ""))
    return "\n".join(lines + result.notes + ([stats.note] if stats else []) + [NOTE]) + "\n"
