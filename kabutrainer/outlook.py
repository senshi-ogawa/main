"""今後の見通し。今出ている分析手法を根拠に、5通りの進み方を見込みの高い順に並べる。

画面 (Qt) には依存しない。受け取った株価（練習日まで）だけで計算し、先の株価は使わない。

1. 出発点は、この銘柄の過去で、それぞれの進み方がどれくらいあったか（今と似た場面を重く見る）。
2. 分析手法 (reasons) が強く支える進み方ほど増やし、支えのない進み方は減らす。
増減の幅 (LIFT) はアプリが決めたもので、当たる割合から求めたものではない。そのため、同じ方法を過去で試した結果を必ず添える。

似ているかは、最近の上げ下げ、60本の中での高さ、値動きの荒さで比べる。値動きの大きさは、
その時々のふだんの揺れ（1本ごとの変化率のばらつき）で割り、荒い時期と静かな時期を比べられるようにする。
"""
from __future__ import annotations

import math
from html import escape
from typing import List, NamedTuple, Optional, Sequence, Tuple

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

from .analysis import DOWN, UP, Finding, analyze
from .chart_data import ChartData
from .pattern_stats import CLEAR, PatternStats
from .reasons import SIDE, Reason, backing, reasons, support

HORIZONS = (5, 20)
BACK = 60          # 似ているかを調べるのに使う本数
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


class _Past(NamedTuple):
    features: np.ndarray
    sigma: np.ndarray
    usable: np.ndarray


def _past(data: ChartData) -> Optional[_Past]:
    n = len(data)
    if n <= BACK + 1:
        return None
    close = np.where(data.close > 0, data.close, np.nan)
    log = np.log(close)
    step = np.diff(log, prepend=np.nan)
    sigma, short, place = (np.full(n, np.nan) for _ in range(3))
    sigma[BACK:] = sliding_window_view(step, BACK)[1:].std(axis=1)
    short[BACK:] = sliding_window_view(step, 20)[BACK - 19:].std(axis=1)
    window = sliding_window_view(log, BACK)[1:]
    low, high = window.min(axis=1), window.max(axis=1)
    sigma[sigma < 1e-6] = np.nan
    with np.errstate(divide="ignore", invalid="ignore"):
        place[BACK:] = (log[BACK:] - low) / (high - low)
        columns = [place, np.log(short / sigma)]
        for k in (5, 20, BACK):
            move = np.full(n, np.nan)
            move[k:] = log[k:] - log[:-k]
            columns.append(move / (sigma * math.sqrt(k)))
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


def _findings(data: ChartData, now: int) -> List[Finding]:
    """now の足までの分析。集計 (pattern_stats) と同じく、指標に必要な分だけを切り出す。"""
    part = ChartData(data.dates[max(0, now - 400):now + 1],
                     *(getattr(data, k)[max(0, now - 400):now + 1] for k in ("open", "high", "low", "close", "volume")))
    return analyze(part, len(part) - BACK, len(part) - 1).findings


def _blend(counts: np.ndarray, base: np.ndarray, backed: Sequence[float]) -> np.ndarray:
    """似た場面の回数と過去全体の割合を、手法の支えで増減した見込み。合計1。"""
    start = (counts + SETTLE * base) / (counts.sum() + SETTLE)
    out = start * (LIFT[0] + LIFT[1] * np.asarray(backed))
    return out / out.sum()


def _trial(data: ChartData, past: _Past, kinds: np.ndarray, days: int) -> Trial:
    """同じ方法を過去の日に当てはめ、1位のとおりになったかを数える。どの日も、その日までに分かっていた結果だけで選ぶ。"""
    known = np.flatnonzero(kinds >= 0)
    points = known[known >= BACK + 500]
    points = points[::-1][::max(days, math.ceil(len(points) / TRIALS))]
    tries = hits = plain = 0
    for now in points:
        rows = known[known <= now - days]
        alike = _alike(past, rows, now, days) if len(rows) else []
        if len(alike) < LEAST:
            continue
        base = _shares(kinds[rows]) / len(rows)
        share = _blend(_shares(kinds[alike]), base, support(reasons(_findings(data, int(now)))))
        tries += 1
        hits += int(share.argmax() == kinds[now])
        plain += int(base.argmax() == kinds[now])
    return Trial(tries, hits, plain)


def read(data: ChartData, days: int) -> Optional[Outlook]:
    """最後の足から days 本後までの見通し。データが足りなければ None。"""
    past = _past(data)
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
    used = reasons(_findings(data, now))
    share = _blend(counts, base, support(used))
    for k in np.argsort(-share, kind="stable"):
        # 値段の目安は、回数が少ないと偏るので、そのときは過去全体から出す
        source = final[alike][kinds[alike] == k] if counts[k] >= 10 else final[rows][kinds[rows] == k]
        low, high = np.quantile(source, (0.25, 0.75)) if len(source) else (np.nan, np.nan)
        price = float(data.close[now])
        out.append(Scenario(int(k), int(counts[k]), float(share[k]), float(base[k]),
                            price * math.exp(low * unit), price * math.exp(high * unit), backing(used, int(k))))
    return Outlook(days, len(alike), out, _trial(data, past, kinds, days), used)


def evidence(data: ChartData, stats: Optional[PatternStats], days: int) -> List[Tuple[str, float, float, int]]:
    """今出ている手法のうち、全銘柄の過去で、いつもとはっきり差があったもの。

    (手法の名前, 上がっていた割合, いつもの割合, 回数)。差の大きい順。
    """
    if stats is None or data.hourly:
        return []
    out = {}
    for f in _findings(data, len(data) - 1):
        s = stats.get(f, days)
        if s is not None and abs(s.hit(f.direction) - s.base(f.direction)) >= CLEAR * s.error:
            out[f.name] = (f.name, s.up, s.base_up, s.count)
    return sorted(out.values(), key=lambda x: -abs(x[1] - x[2]))[:5]


def to_html(look: Optional[Outlook], found: Sequence[Tuple[str, float, float, int]], data: ChartData,
            decimals: int, days: int) -> str:
    """「今後の見通し」タブに出す文章。"""
    grey = "color:#777;"
    if look is None:
        return ("<p>過去の株価が足りないか、値動きがないため、見通しを出せません。<br>"
                f"今と似た場面が{LEAST}回以上見つかると出ます。</p>")
    ups, downs = (sum(r.direction == d for r in look.used) for d in (UP, DOWN))
    t = look.trial
    html = (f"<p style='margin:0 0 4px 0;'><b>{look.days}日後までの見通し</b>（見込みの高い順）<br>"
            f"今出ている手法：上向き{ups}、下向き{downs}、どちらでもない{len(look.used) - ups - downs}"
            + (f"<br>過去に1位のとおりになった割合：{t.hits / t.tries:.0%}（{t.tries}回で試した結果）"
               if t.tries >= 20 else "") + "</p>")
    for n, s in enumerate(look.scenarios, 1):
        name, what, color = SCENARIOS[s.kind]
        html += (f"<p style='margin:8px 0 0 0;'><b>{n}位　<span style='color:{color};'>{name}　{s.share:.0%}</span></b>"
                 f"　<span style='{grey}'>（いつもは{s.base:.0%}）</span><br>"
                 f"<span style='color:{color};'>{'█' * round(s.share * 20)}</span><br>{what}。</p>")
        if s.reasons:
            torn = s.kind == SIDE and any(r.direction for r in s.reasons)
            html += "<p style='margin:0;'><b>根拠</b>" \
                    + ("：上向きと下向きの手法が打ち消し合っている" if torn else "") + "</p>"
            html += "".join(f"<p style='margin:0 0 0 8px;'>・<b>{escape(r.name)}</b>：{escape(r.why)}</p>"
                            for r in s.reasons)
        else:
            html += f"<p style='margin:0; {grey}'>根拠になる手法は、今は出ていません。</p>"
        html += (f"<p style='margin:0; {grey}'>値段の目安 {s.low:,.{decimals}f}〜{s.high:,.{decimals}f}"
                 f"　似た場面では{look.total}回のうち{s.count}回</p>")
    first, second = look.scenarios[:2]
    notes = []
    if first.share - second.share < 0.1:
        notes.append("1位と2位の差は小さく、どちらになってもおかしくありません。")
    if t.tries >= 20:
        better = t.hits - t.plain
        verdict = ("手法を見る効果は、この銘柄では見られません。" if better <= 0 else
                   "差はわずかで、偶然かもしれません。" if better < 2 * math.sqrt(t.tries) * 0.5 else
                   "手法を見る効果が見られます。")
        notes.append(f"この方法を過去の{t.tries}回で試すと、1位のとおりになったのは{t.hits}回（{t.hits / t.tries:.0%}）でした。"
                     f"手法を見ずに、いつも多いものを選ぶだけなら{t.plain}回（{t.plain / t.tries:.0%}）です。{verdict}")
    else:
        notes.append("過去の株価が短いため、この方法がどれくらい当たるかは調べられませんでした。")
    html += "<p style='margin:10px 0 2px 0;'><b>どれくらい信じてよいか</b></p>" \
            + "".join(f"<p style='margin:0 0 2px 0;'>・{x}</p>" for x in notes)
    if found:
        html += f"<p style='margin:10px 0 2px 0;'><b>今出ている手法の過去の成績</b>（{look.days}日後、全銘柄）</p>"
        html += "".join(f"<p style='margin:0 0 2px 0;'>・{escape(name)}：上がっていた割合 {up:.0%}"
                        f"（いつもは{base:.0%}、{count:,}回）</p>" for name, up, base, count in found)
        html += f"<p style='margin:0; {grey}'>いつもとはっきり差があった手法だけです。見込みの計算には入れていません。" \
                "この成績だけは、練習日より後の期間も含めた集計です。</p>"
    return html + (f"<p style='margin:10px 0 0 0; {grey}'>「横ばい」は、ふだんの{look.days}日間の揺れの半分より小さい動きです。"
                   "見込みは、この銘柄の過去の割合を、手法の支えで増減したものです。増減の幅はアプリが決めたもので、"
                   "これからそうなることを約束するものではありません。</p>")
