"""今後の見通し。今の並びを核に、5通りの進み方を見込みの高い順に並べる。

画面 (Qt) には依存しない。受け取った株価（練習日まで）だけで計算し、先の株価は使わない。

1. 出発点は、この銘柄の過去で、ローソク足と移動平均線の並びが今と似ていた場面の、その後。
2. 並び、節目、その他の指標 (reasons) が強く支える進み方ほど増やし、支えのない進み方は減らす。
重さ (reasons.SHARES) と増減の幅 (LIFT) はアプリが決めたもので、当たる割合から求めたものではない。
そのため、同じ方法を過去で試した結果を必ず添える。

並びの近さは、終値と移動平均線（チャートに出ている期間。averages）の間隔と傾き、最後の3本の足の動きとひげで比べる。値動きの大きさは、
その時々のふだんの揺れ（1本ごとの変化率のばらつき）で割り、荒い時期と静かな時期を比べられるようにする。
"""
from __future__ import annotations

import math
from html import escape
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from . import averages as av
from . import lineup
from .analysis import DOWN, UP, Finding, Result, analyze, definition_html
from .chart_data import ChartData
from .pattern_stats import CLEAR, PatternStats
from . import technique as tq
from .reasons import AVERAGES, LEVELS, MINE, OTHERS, SIDE, Reason, backing, reasons, support, tier

HORIZONS = (5, 20)
BACK = 60          # ふだんの揺れを測る本数。形や流れも、ふつうはこの本数で見る
WIDEST = 400       # 形や流れを見る本数の上限
SHOWN = 2          # いつも出す順位。残りは、見たいときだけ開く
LOOK = 60          # 似た場面を集める数
LEAST = 30         # 似た場面がこれより少なければ、見通しを出さない
TRIALS = 60        # この方法を過去で試す回数の上限
LIFT = (0.5, 2.5)  # 手法の支えで割合を何倍にするか。支えがなければ0.5倍、5通りに同じだけなら1倍、全部なら3倍
SETTLE = 30        # 似た場面の数が少ないほど、過去全体の割合に寄せる
FLAT = 0.5         # ふだんの揺れの何倍までを横ばいとするか

SCENARIOS = (
    ("上へ進む", "大きく下げることなく、今より高くなる", "#c62828"),
    ("下げてから上がる", "いったん大きく下げた後、今より高くなる", "#ad5a00"),
    ("横ばい", "今の値段の近くにとどまる", "#555555"),
    ("上げてから下がる", "いったん大きく上げた後、今より安くなる", "#5e5aa8"),
    ("下へ進む", "大きく上げることなく、今より安くなる", "#1565c0"),
)


class Scenario(NamedTuple):
    kind: int           # SCENARIOS の番号
    count: int          # 似た場面のうち、こうなった回数
    share: float        # 見込み
    base: float         # 似ているかに関係なく、過去全体でこうなった割合
    low: float          # そうなったときの値段の目安（真ん中の半分が入る範囲）
    high: float
    reasons: List[Reason]   # 根拠になる手法


class Trial(NamedTuple):
    tries: int
    hits: int           # 1位の見通しのとおりになった回数
    plain: int          # 似た場面を探さず、過去全体で多いものを選んだだけで当たった回数


class Outlook(NamedTuple):
    days: int
    total: int          # 似た場面の数
    scenarios: List[Scenario]   # 可能性の高い順
    trial: Trial
    used: List[Reason]  # 今出ている手法のすべて
    stages: List[Tuple[str, int, float]]   # 並びだけ、節目も、指標も見たときの (見たもの, 1位, 見込み)
    width: int          # 形や流れを見た本数


_tried: Dict[tuple, Tuple[int, int]] = {}   # 過去の日で試した結果。(当たったか, いつも多いものなら当たったか)


class _Past(NamedTuple):
    features: np.ndarray
    sigma: np.ndarray
    usable: np.ndarray


def _past(data: ChartData, lines: av.Lines = av.STANDARD) -> Optional[_Past]:
    n = len(data)
    if n <= BACK + 1:
        return None
    close = np.where(data.close > 0, data.close, np.nan)
    log = np.log(close)
    step = np.diff(log, prepend=np.nan)
    sigma = np.full(n, np.nan)
    sigma[BACK:] = sliding_window_view(step, BACK)[1:].std(axis=1)
    sigma[sigma < 1e-6] = np.nan
    with np.errstate(divide="ignore", invalid="ignore"):
        means = [np.log(x.values(data.close)) for x in lines if x.key]
        slope = np.full(n, np.nan)
        main = means[-2] if len(means) > 1 else means[0]
        slope[5:] = main[5:] - main[:-5]
        columns = [(a - b) / sigma for a, b in zip([log] + means, means)] + [slope / sigma]
        for k in range(3):
            move = np.full(n, np.nan)
            move[k:] = step[:n - k]
            columns.append(move / sigma)
        body = np.maximum(data.open, data.close), np.minimum(data.open, data.close)
        columns += [np.log(data.high / body[0]) / sigma, np.log(body[1] / data.low) / sigma]
    features = np.column_stack(columns)
    return _Past(features, sigma, np.isfinite(features).all(axis=1))


def _outcomes(data: ChartData, past: _Past, days: int) -> Tuple[np.ndarray, np.ndarray]:
    """各日の days 本後までの結果。(SCENARIOS の番号、分からなければ -1。終値の動きをふだんの揺れで割った値)。"""
    n = len(data)
    kinds, final = np.full(n, -1), np.full(n, np.nan)
    if n <= days:
        return kinds, final
    log = np.log(np.where(data.close > 0, data.close, np.nan))
    ahead = sliding_window_view(log, days)[1:] - log[:n - days, None]
    ahead = ahead / (past.sigma[:n - days, None] * math.sqrt(days))
    last, top, bottom = ahead[:, -1], ahead.max(axis=1), ahead.min(axis=1)
    kind = np.where(last > FLAT, np.where(bottom < -FLAT, 1, 0),
                    np.where(last < -FLAT, np.where(top > FLAT, 3, 4), 2))
    ok = past.usable[:n - days] & np.isfinite(ahead).all(axis=1)
    kinds[:n - days] = np.where(ok, kind, -1)
    final[:n - days] = last
    return kinds, final


def _alike(past: _Past, rows: np.ndarray, now: int, days: int) -> List[int]:
    """rows のうち now に似た場面。続いた日は同じ場面なので、間を空けて選ぶ。"""
    x = past.features[rows]
    spread = x.std(axis=0)
    spread[spread < 1e-9] = 1.0
    far = (((x - past.features[now]) / spread) ** 2).sum(axis=1)
    gap = max(3, days // 2)
    free = np.ones(len(past.usable), dtype=bool)
    # 似ていない場面まで数合わせで入れないよう、全体の2割までにする
    limit = min(LOOK, max(LEAST, len(rows) // (gap * 5)))
    out: List[int] = []
    for i in rows[np.argsort(far, kind="stable")]:
        if free[i]:
            out.append(int(i))
            if len(out) == limit:
                break
            free[max(0, i - gap + 1):i + gap] = False
    return out


def _shares(kinds: np.ndarray) -> np.ndarray:
    return np.bincount(kinds, minlength=len(SCENARIOS))


def examine(data: ChartData, now: int, width: int = BACK, lines: av.Lines = av.STANDARD,
            own: Sequence[tq.Technique] = ()) -> Result:
    """now の足での並び、節目、手法。核になるものから順に並べる。width は、形や流れを見る本数。

    own は、利用者が読み込んだ手法。その日までの株価で計算し、「登録した手法」として根拠に加える。

    集計 (pattern_stats) と同じく、指標に必要な分だけを切り出して調べ、位置は data の何本目かに直す。
    """
    start = max(0, now - max(WIDEST, width, max(x.reach for x in lines) + 260))   # 260 は、離れすぎを1年と比べる分
    part = ChartData(data.dates[start:now + 1],
                     *(getattr(data, k)[start:now + 1] for k in ("open", "high", "low", "close", "volume")))
    result = analyze(part, len(part) - width, len(part) - 1, lines)
    lined = lineup.read(part, lines)
    if any(f.name.startswith("パーフェクトオーダー") for f in result.findings):   # 同じ並びを2度数えない
        lined = [f for f in lined if not f.name.startswith((lineup.FLOW, lineup.NEAR))]
    found = lined + result.findings + (tq.findings(own, part) if own else [])
    for f in found:
        f.points = [(i + start, v) for i, v in f.points]
        f.lines = [[(i + start, v) for i, v in line] for line in f.lines]
    found.sort(key=lambda f: (tier(f), f.category, not f.name.startswith(lineup.NOW), -f.score))
    return Result(max(0, now - width + 1), now, found, result.notes)


def span(first: int, last: int) -> int:
    """選んだ範囲の本数を、見通しに使える本数にする。"""
    return min(WIDEST, max(BACK, last - first + 1))


def _blend(counts: np.ndarray, base: np.ndarray, backed: Sequence[float]) -> np.ndarray:
    """似た場面の回数と過去全体の割合を、手法の支えで増減した見込み。合計1。"""
    start = (counts + SETTLE * base) / (counts.sum() + SETTLE)
    out = start * (LIFT[0] + LIFT[1] * np.asarray(backed))
    return out / out.sum()


def _trial(data: ChartData, past: _Past, kinds: np.ndarray, days: int, width: int,
           lines: av.Lines, own: Sequence[tq.Technique] = ()) -> Trial:
    """同じ方法を過去の日に当てはめ、1位のとおりになったかを数える。どの日も、その日までに分かっていた結果だけで選ぶ。"""
    known = np.flatnonzero(kinds >= 0)
    points = known[known >= BACK + 500]
    # 日を進めても同じ日を試すようにして、前に試した結果を使い回す
    step = days * max(1, math.ceil(len(points) / TRIALS / days))
    total = np.cumsum(data.close)
    tries = hits = plain = 0
    mine = tq.signature(own) if own else ""
    for now in points[points % step == 0]:
        key = (data.dates[0], data.dates[now], float(data.close[now]), float(total[now]), days, width, lines, mine)
        if key in _tried:
            hit, usual = _tried[key]
            tries, hits, plain = tries + 1, hits + hit, plain + usual
            continue
        rows = known[known <= now - days]
        alike = _alike(past, rows, now, days) if len(rows) else []
        if len(alike) < LEAST:
            continue
        base = _shares(kinds[rows]) / len(rows)
        share = _blend(_shares(kinds[alike]), base, support(reasons(examine(data, int(now), width, lines, own).findings)))
        hit, usual = int(share.argmax() == kinds[now]), int(base.argmax() == kinds[now])
        if len(_tried) > 20_000:
            _tried.clear()
        _tried[key] = hit, usual
        tries, hits, plain = tries + 1, hits + hit, plain + usual
    return Trial(tries, hits, plain)


def read(data: ChartData, days: int, width: int = BACK, lines: av.Lines = av.STANDARD,
         own: Sequence[tq.Technique] = ()) -> Optional[Outlook]:
    """最後の足から days 本後までの見通し。width は、形や流れを見る本数。own は読み込んだ手法。データが足りなければ None。"""
    past = _past(data, lines)
    now = len(data) - 1
    if past is None or not past.usable[now]:
        return None
    kinds, final = _outcomes(data, past, days)
    rows = np.flatnonzero(kinds >= 0)
    alike = _alike(past, rows, now, days) if len(rows) else []
    if len(alike) < LEAST:
        return None
    base = _shares(kinds[rows]) / len(rows)
    counts = _shares(kinds[alike])
    unit = past.sigma[now] * math.sqrt(days)
    out = []
    used = reasons(examine(data, now, width, lines, own).findings)
    stages = []
    steps = [("並びだけ", AVERAGES), ("節目も見ると", LEVELS), ("指標も見ると", OTHERS)]
    if own:
        steps.append(("登録した手法も見ると", MINE))
    for name, top in steps:
        share = _blend(counts, base, support([r for r in used if r.tier <= top]))
        stages.append((name, int(share.argmax()), float(share.max())))
    for k in np.argsort(-share, kind="stable"):
        # 値段の目安は、回数が少ないと偏るので、そのときは過去全体から出す
        source = final[alike][kinds[alike] == k] if counts[k] >= 10 else final[rows][kinds[rows] == k]
        low, high = np.quantile(source, (0.25, 0.75)) if len(source) else (np.nan, np.nan)
        price = float(data.close[now])
        out.append(Scenario(int(k), int(counts[k]), float(share[k]), float(base[k]),
                            price * math.exp(low * unit), price * math.exp(high * unit), backing(used, int(k))))
    return Outlook(days, len(alike), out, _trial(data, past, kinds, days, width, lines, own), used, stages, width)


def evidence(data: ChartData, stats: Optional[PatternStats], days: int,
             width: int = BACK, lines: av.Lines = av.STANDARD,
             own: Sequence[tq.Technique] = ()) -> List[Tuple[str, float, float, int]]:
    """今出ている手法のうち、全銘柄の過去で、いつもとはっきり差があったもの。

    (手法の名前, 上がっていた割合, いつもの割合, 回数)。差の大きい順。
    """
    if stats is None or data.hourly:
        return []
    out = {}
    for f in examine(data, len(data) - 1, width, lines, own).findings:
        s = stats.get(f, days)
        if s is not None and abs(s.hit(f.direction) - s.base(f.direction)) >= CLEAR * s.error:
            out[f.name] = (f.name, s.up, s.base_up, s.count)
    return sorted(out.values(), key=lambda x: -abs(x[1] - x[2]))[:5]


def _arrow(direction: int) -> str:
    return {UP: "<span style='color:#c62828;'>↑</span>", DOWN: "<span style='color:#1565c0;'>↓</span>"}.get(direction, "―")


def _why(r: Reason) -> str:
    """名前の後に続ける短い理由。定義のある法則は、同じことを2度書かないよう、定義だけを赤い太字で添える。"""
    return definition_html(r.name) or f"：{escape(r.why)}"


def _scenario(n: int, s: Scenario, decimals: int) -> str:
    grey = "color:#777;"
    name, what, color = SCENARIOS[s.kind]
    html = (f"<p style='margin:8px 0 0 0;'><b>{n}位　<span style='color:{color};'>{name}　{s.share:.0%}</span></b>"
            f"　<span style='{grey}'>（いつもは{s.base:.0%}）</span><br>"
            f"<span style='color:{color};'>{'█' * round(s.share * 20)}</span><br>{what}。"
            f"値段の目安 {s.low:,.{decimals}f}〜{s.high:,.{decimals}f}</p>")
    if not s.reasons:
        return html + f"<p style='margin:0; {grey}'>根拠になる手法は、今は出ていません。</p>"
    torn = s.kind == SIDE and any(r.direction for r in s.reasons)
    html += "<p style='margin:0;'><b>根拠</b>" + ("：上向きと下向きの手法が打ち消し合っている" if torn else "") + "</p>"
    return html + "".join(f"<p style='margin:0 0 0 8px;'>・<b>{escape(r.name)}</b>{_why(r)}</p>"
                          for r in s.reasons)


def to_html(look: Optional[Outlook], found: Sequence[Tuple[str, float, float, int]], data: ChartData,
            decimals: int, days: int, more: bool = False, averages: str = "") -> str:
    """「今後の見通し」タブと、最新の足を含む「分析」に出す文章。more なら、見込みの低い進み方と成績も出す。averages は、使った移動平均線の説明。"""
    grey = "color:#777;"
    if look is None:
        return ("<p>過去の株価が足りないか、値動きがないため、見通しを出せません。<br>"
                f"今と似た場面が{LEAST}回以上見つかると出ます。長い移動平均線を使うほど、長い期間の株価が要ります。</p>"
                + (f"<p>{escape(averages)}</p>" if averages else ""))
    t = look.trial
    html = f"<p style='margin:0 0 4px 0;'><b>{look.days}日後までの見通し</b>（形と流れは直近{look.width}本）"
    if averages:
        html += f"<br>{escape(averages)}"
    if t.tries >= 20:
        html += (f"<br>過去に1位のとおりになった割合：{t.hits / t.tries:.0%}"
                 f"（いつも多いものを選ぶだけなら{t.plain / t.tries:.0%}）")
    html += "</p>"
    for n, s in enumerate(look.scenarios[:SHOWN], 1):
        html += _scenario(n, s, decimals)
    for title, tiers, most in (("核になる今の並び", range(AVERAGES + 1), 2), ("過去の節目", (LEVELS,), 2),
                               ("登録した手法", (MINE,), 4)):
        rows = [r for k in tiers for r in [r for r in look.used if r.tier == k][:most]]
        if rows:
            html += f"<p style='margin:8px 0 0 0;'><b>{title}</b></p>" + "".join(
                f"<p style='margin:0 0 0 8px;'>{_arrow(r.direction)} {escape(r.name)}{_why(r)}</p>" for r in rows)
    html += "<p style='margin:8px 0 0 0;'><b>予想の組み立て</b>（1位の変わり方）</p>" + "".join(
        f"<p style='margin:0 0 0 8px;'>{n}. {name}：{SCENARIOS[kind][0]} {share:.0%}</p>"
        for n, (name, kind, share) in enumerate(look.stages, 1))
    first, second = look.scenarios[:2]
    notes = []
    if first.share - second.share < 0.1:
        notes.append("1位と2位の差は小さく、どちらになってもおかしくありません。")
    if t.tries >= 20:
        better = t.hits - t.plain
        verdict = ("並びや手法を見る効果は、この銘柄では見られません。" if better <= 0 else
                   "差はわずかで、偶然かもしれません。" if better < 2 * math.sqrt(t.tries) * 0.5 else
                   "並びや手法を見る効果が見られます。")
        notes.append(f"上の割合は、過去の{t.tries}回で試した結果です。{verdict}")
    else:
        notes.append("過去の株価が短いため、この方法がどれくらい当たるかは調べられませんでした。")
    html += "<p style='margin:8px 0 2px 0;'><b>どれくらい信じてよいか</b></p>" \
            + "".join(f"<p style='margin:0 0 2px 0;'>・{x}</p>" for x in notes)
    html += (f"<p style='margin:8px 0 0 0;'><a href='more'>"
             f"{'▲ 見込みの低い進み方と、くわしい成績を閉じる' if more else '▼ 見込みの低い進み方と、くわしい成績を見る'}</a></p>")
    if not more:
        return html
    for n, s in enumerate(look.scenarios[SHOWN:], SHOWN + 1):
        html += _scenario(n, s, decimals)
    if found:
        html += f"<p style='margin:10px 0 2px 0;'><b>今出ている手法の過去の成績</b>（{look.days}日後、全銘柄）</p>"
        html += "".join(f"<p style='margin:0 0 2px 0;'>・{escape(name)}{definition_html(name)}：上がっていた割合 {up:.0%}"
                        f"（いつもは{base:.0%}、{count:,}回）</p>" for name, up, base, count in found)
        html += f"<p style='margin:0; {grey}'>いつもとはっきり差があった手法だけです。見込みの計算には入れていません。" \
                "この成績だけは、練習日より後の期間も含めた集計です。</p>"
    return html + (f"<p style='margin:10px 0 0 0; {grey}'>「横ばい」は、ふだんの{look.days}日間の揺れの半分より小さい動きです。"
                   f"見込みは、並びが似た過去の{look.total}回のその後を、手法の支えで増減したものです。"
                   "ローソク足と移動平均線の並びを最も重く（合わせて6割まで）、節目とその他の指標を2割ずつまで見ます。"
                   + ("読み込んだ手法（登録した手法）も2割まで見ます。" if any(r.tier == MINE for r in look.used) else "") +
                   "この重さはアプリが決めたもので、これからそうなることを約束するものではありません。</p>")
