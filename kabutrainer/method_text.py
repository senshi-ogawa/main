"""手法の型と練習の記録から、AIにも人にも読める文章を作る。画面 (Qt) には依存しない。

建玉がない状態から買い始めて、また建玉がなくなるまでを「1回」と数える。
"""
from __future__ import annotations

import datetime as dt
from collections import Counter
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Sequence, Tuple

from . import method as md
from .chart_data import ChartData
from .data.store import Bar
from .hourly import shown
from .position import price_text
from .practice import Costs, Day, Session
from . import stall
from .rules import STALL, STEPS, Method, Rulebook, Series

FEW = 30            # これより少なければ、成績は目安にならないと書く
DETAILS = 30        # 1回ごとの記録を書く上限
# 各段階に進める建玉の状態
WHEN = ("建玉がないとき", "買いだけを持つとき、または売りが買いより少ないとき", "買いと、買い以下の数の売りを両方持つとき",
        "売りを持つとき", "売りを買い戻した後で、買いだけを持つとき", "売りを買い戻した後で、買いだけを持つとき")
REQUEST = """次の手法と練習の記録を読んで、答えてください。

1. 手法の決まりのうち、あいまいで人によって判断が分かれるところ。
2. 負けた回に共通すること。回の番号と日付を挙げてください。
3. 型どおりに動いた回と、型と違う動きをした回の差。回数が少なければ、そう書いてください。
4. 次の練習で試す変更を1つ。何がどうなれば良くなったと言えるかも書いてください。

記録にないことは推測せず、「記録にない」と書いてください。"""


@dataclass
class Try:
    session: Session
    start: str                              # 最初の注文を判断した日
    end: str = ""                           # 建玉がなくなった日。空なら途中
    profit: float = 0.0                     # 手数料と税金を引いた損益 (円)
    worst: float = 0.0                      # 途中の終値で、いちばん悪かった損益
    step: int = 1                           # 進んだいちばん先の段階
    stopped: bool = False                   # やめる条件に達した日があったか
    days: List[Day] = field(default_factory=list)
    off: Dict[str, List[str]] = field(default_factory=dict)  # 型と違った日と理由


def tries(session: Session, bars: Sequence[Bar], costs: Costs, method: Method,
          rate: Callable[[dt.date, bool], float] = lambda d, opening: 1.0) -> Tuple[List[Try], Dict[str, List[str]]]:
    """1つの練習の中の各回と、建玉がない間に型と違った日。"""
    bars = [b for b in bars if b.date <= session.current_date]
    index = {b.date.isoformat(): i for i, b in enumerate(bars)}
    days = [d for d in session.days if d.date in index]
    if not days:
        return [], {}
    last = bars[-1].date.isoformat()
    series = Series(ChartData.from_bars(bars))
    found = md.states(session, {b.date.isoformat(): b.close for b in bars}, [d.date for d in days] + [last], costs, rate)
    out: List[Try] = []
    waiting: Dict[str, List[str]] = {}
    accounts = session.accounts(costs)
    now, base = None, 0.0  # base は、この回が始まる前までの損益
    for day in days:
        state = found[day.date]
        off = md.check(method, state, day.order, day.mode, series, index[day.date])
        filled = bool(day.order) and not day.rejected
        if now is None and filled:
            now = Try(session, day.date)
            out.append(now)
        if now is None:
            if off:
                waiting[day.date] = off
            continue
        now.days.append(day)
        if off:
            now.off[day.date] = off
        if state.long or state.short:
            now.step = max(now.step, state.step)
            now.worst = min(now.worst, state.profit - base)
            now.stopped = now.stopped or md.must_stop(method, state)
        if filled:
            a = accounts.at(day.fill_date)
            if not a.lots:
                total = a.cash - a.deposited
                now.end, now.profit, base = day.fill_date, total - base, total
                now.worst = min(now.worst, now.profit)
                now = None
    if now is not None:
        now.profit = found[last].profit - base
        now.worst = min(now.worst, now.profit)
        now.step = max(now.step, found[last].step)
    return out, waiting


def _yen(value: float) -> str:
    return f"{value:+,.0f}円"


def _score(items: Sequence[Try]) -> str:
    if not items:
        return "0回"
    wins = sum(t.profit > 0 for t in items)
    total = sum(t.profit for t in items)
    return f"{len(items)}回（勝ち{wins}回、勝率{wins / len(items) * 100:.0f}%、合計 {_yen(total)}、" \
           f"1回の平均 {_yen(total / len(items))}）"


def _method_lines(method: Method, book: Rulebook) -> List[str]:
    lines = [f"# 手法：{method.name}", "", "## 考え方", method.idea or "（書いていない）", "", "## 決まり",
             "- 判断は1日1回、その日の終値が決まった後に、日足だけを見て行う。",
             "- 注文は、判断した次の日の始値で約定する。",
             "- 買いと売り建ては、同じ銘柄で同時に持てる。",
             "- 1単元は、株なら100株。為替は練習で決めた通貨の数。",
             "- 全体の損益は、練習を始めてからの確定した損益と含み損益の合計。前の回の損益も入る。",
             "- 同じ日に2つ以上の合図が出たら、どれか1つを選ぶ。", ]
    if any(s.signal and {s.signal.left, s.signal.right} & set(STALL) for s in method.steps):
        lines.append(f"- もみ合いの上限・下限は、終値が{stall.DAYS}日間、1日の平均の値幅の{stall.WIDTH:g}倍以内で行き来したときに決まる線。"
                     "終値が線を抜けた日まで有効で、もみ合いがない日は合図は出ない。")
    lines += ["", "## 段階ごとの動き"]
    for n, (name, step) in enumerate(zip(STEPS, method.steps), 1):
        do = {1: f"{step.units}単元を買う", 2: f"{step.units}単元を売り建てる", 3: f"{step.units}単元を売り建てる",
              4: "売り建てを全部買い戻す", 5: f"{step.units}単元を買い増す", 6: "買いを全部売る"}[n]
        lines += [f"### {n}. {name}", f"- 使う場面: {WHEN[n - 1]}",
                  f"- 合図: {step.signal.text}" if step.signal else "- 合図: 決めていない（自分で判断する）",
                  f"- すること: {do}"]
        if step.note:
            lines.append(f"- メモ: {step.note}")
    lines += ["", "## 上限とやめる条件", f"- 買いを持つのは最大{method.max_units}単元まで。",
              f"- {method.stop_text}になったら、合図より先に決済する。" if method.stop_loss
              else "- やめる条件は決めていない。"]
    rules = [r.text for r in book.rules if r.enabled]
    if book.text.strip() or rules:
        lines += ["", "## あわせて守る取引ルール"] + ([book.text.strip()] if book.text.strip() else [])
        lines += [f"- {t}" for t in rules]
    return lines


def _try_lines(n: int, t: Try) -> List[str]:
    s, unit = t.session, "通貨" if t.session.fx else "株"
    result = _yen(t.profit) + ("" if t.end else "（建玉が残っている。最後の終値での計算）")
    lines = [f"### {n}回目：{s.code} {s.name}　{shown(t.start)} 〜 {shown(t.end or s.current)}{'　（1時間足）' if s.hourly else ''}",
             f"- 損益: {result}　途中でいちばん悪かった損益: {_yen(t.worst)}",
             f"- 進んだ段階: {t.step} {STEPS[t.step - 1]}　型と違った日: {len(t.off)}日／{len(t.days)}日"]
    if t.stopped:
        lines.append("- やめる条件に達した日があった")
    for d in t.days:
        memo = " ".join(d.memo.split())
        if not (d.order or memo or d.date in t.off):
            continue
        text = f"- {shown(d.date)} {d.action}"
        if d.order:
            text += f" {abs(d.order):,}{unit}" + (f"（約定せず：{d.rejected}）" if d.rejected
                                                  else f"（{shown(d.fill_date)} に {price_text(s, d.price)} で約定）")
        if memo:
            text += f"　理由: {memo}"
        if d.date in t.off:
            text += f"　型と違う: {'、'.join(t.off[d.date])}"
        lines.append(text)
    return lines


def write(method: Method, book: Rulebook, sessions: Sequence[Session], bars_of: Callable[[Session], Sequence[Bar]],
          costs: Costs, rate_for: Callable[[Session], Callable[[dt.date, bool], float]], request: bool = True) -> str:
    """手法の文章。sessions のうち、この型を使ったものだけを集計する。"""
    found: List[Try] = []
    waiting: List[List[str]] = []
    used = [s for s in sessions if s.method == method.id]
    skipped = 0
    for s in used:
        try:
            one, idle = tries(s, bars_of(s), costs, method, rate_for(s))
        except (KeyError, ValueError):  # 株価やドル円のデータがない
            skipped += 1
            continue
        found += one
        waiting += idle.values()
    found.sort(key=lambda t: (t.session.start, t.start))
    hourly = sum(t.session.hourly for t in found)
    done, rest = [t for t in found if t.end], [t for t in found if not t.end]
    lines = [REQUEST, "", "---", ""] if request else []
    lines += _method_lines(method, book) + ["", "## 練習の成績"]
    if not found:
        lines.append("この型を使った売買の記録は、まだない。")
    else:
        lines += ["建玉がない状態から始めて、また建玉がなくなるまでを1回と数える。損益は手数料と税金を引いた額。",
                  f"- 終わった回: {_score(done)}"]
        if done:
            kept, broke = [t for t in done if not t.off], [t for t in done if t.off]
            length = sum(len(t.days) for t in done) / len(done)
            lines += [f"- いちばん良い回: {_yen(max(t.profit for t in done))}　"
                      f"いちばん悪い回: {_yen(min(t.profit for t in done))}",
                      f"- 1回の長さの平均: {length:.1f}{'本の足' if hourly else '営業日'}",
                      f"- 最後まで型どおりだった回: {_score(kept)}", f"- 型と違う日があった回: {_score(broke)}"]
        if rest:
            lines.append(f"- 建玉が残っている回: {len(rest)}回（今の損益の合計 {_yen(sum(t.profit for t in rest))}。"
                         "勝率や平均には入れていない）")
        lines += ["", "### 進んだ段階ごとの成績（終わった回）"] if done else []
        for n in range(1, len(STEPS) + 1):
            group = [t for t in done if t.step == n]
            if group:
                lines.append(f"- {n} {STEPS[n - 1]} まで: {_score(group)}")
        reasons = Counter(r for t in found for day in t.off.values() for r in day)
        reasons.update(r for day in waiting for r in day)
        if reasons:
            lines += ["", "### 型と違った動き（多い順）"] + [f"- {r}: {c}日" for r, c in reasons.most_common(10)]
    lines += ["", "## 読むときの注意"]
    if hourly:
        lines.append(f"- 1時間足で練習した回が{hourly}回ある。その回は、決まりの「日」を「1時間足の本数」と読み替えて判定し、次の足の始値で約定した。"
                     "日足の回とは値動きの大きさが違うので、分けて見ること。")
    if found and len(done) < FEW:
        lines.append(f"- 終わった回が{len(done)}回と少ない。この成績だけで、手法の良し悪しは決められない。")
    repeats = sum(any(a.session.symbol == b.session.symbol and a.session.id != b.session.id
                      and a.start <= (b.end or b.session.current) and b.start <= (a.end or a.session.current)
                      for b in found[:i]) for i, a in enumerate(found))
    if repeats:
        lines.append(f"- {repeats}回は、前に練習したのと同じ銘柄の同じ時期と重なる。先の値動きを知っていた可能性がある。")
    back = "1日戻る" if not hourly else "1時間戻る" if hourly == len(found) else "1日戻る・1時間戻る"
    undone = {t.session.id: t.session.undone for t in found if t.session.undone}
    if undone:
        lines.append(f"- {len(undone)}件の練習で「{back}」を合計{sum(undone.values())}回使った。先の値動きを見てから判断し直した可能性がある。")
    if skipped:
        lines.append(f"- 株価のデータがなく、集計に入れられなかった練習が{skipped}件ある。")
    lines += ["- 過去の株価を使った練習の記録で、実際の売買の成績ではない。",
              "- 型を途中で直した場合も、すべての回を今の型で判定している。",
              "- 信用の金利と貸株料は設定の率で入れている。逆日歩、配当、値幅制限による不成立は計算に入っていない。"]
    if found:
        lines += ["", "## 1回ごとの記録"]
        if len(found) > DETAILS:
            lines.append(f"全{len(found)}回のうち、新しい時期の{DETAILS}回。")
        first = max(0, len(found) - DETAILS)
        for n, t in enumerate(found[first:], first + 1):
            lines += _try_lines(n, t) + [""]
    return "\n".join(lines).rstrip() + "\n"
