"""建玉の見える化と助言。買いと売りを組み合わせて損を取り戻す手法の、今の段階を読み取る。

計算だけで作り、先の株価や予想は使わない。画面 (Qt) には依存しない。
「全体の損益」は、練習を始めてからの確定した損益・手数料・税金・含み損益の合計。
"""
from __future__ import annotations

import dataclasses
import datetime as dt
from dataclasses import dataclass, field
from typing import List, Optional

from .hourly import CLOSING_HOUR, is_hourly
from .practice import Costs, Day, Session
from .rules import STEPS


@dataclass
class View:
    """今の建玉の状態。step は STEPS の番号 (1〜)、建玉がなければ 0。"""

    long: int
    long_avg: float
    short: int
    short_avg: float
    profit: float                   # 全体の損益 (円)
    realized: float                 # そのうち確定した分 (手数料・税金を引いた後)
    break_even: Optional[float]     # 全体の損益がゼロになる株価
    step: int
    title: str
    advice: List[str] = field(default_factory=list)

    @property
    def net(self) -> int:
        """差し引き。正なら買い、負なら売りが多い。"""
        return self.long - self.short


def price_text(session: Session, price: float) -> str:
    return f"{price:,.3f}" if session.fx else f"{price:,.1f}"


def _break_even(price: float, rate: float, profit: float, net: int) -> Optional[float]:
    """株価が1動くと損益は net だけ動くので、ゼロになる所は直線で求まる。決済の手数料は含まない。"""
    level = price - profit / (net * rate) if net else 0.0
    return level if level > 0 else None


def _history(session: Session, costs: Costs) -> tuple:
    """今の建玉を持ち始めてから、(売りを買い戻したか, その後に買い増したか)。"""
    covered = added = False
    long = short = 0
    accounts = session.accounts(costs)
    for day in session.fills():
        a = accounts.at(day.fill_date)
        now = a.side(1)[0], a.side(-1)[0]
        covered, added = progress(covered, added, (long, short), now)
        long, short = now
    return covered, added


def progress(covered: bool, added: bool, before: tuple, after: tuple) -> tuple:
    """1回の約定の後の (買い戻したか, 買い増したか)。before と after は (買い, 売り) の数量。"""
    if not any(after):
        return False, False
    if after[1] < before[1]:
        return True, False
    return covered, added or covered and after[0] > before[0]


def step_of(long: int, short: int, profit: float, covered: bool, added: bool) -> int:
    """STEPS の番号 (1〜)。建玉がなければ 0。"""
    if short:
        return 3 if short > long else 2
    if not long:
        return 0
    return (6 if profit > 0 else 5 if added else 4) if covered else 1


def read(session: Session, price: float, rate: float, costs: Costs) -> View:
    a = session.account(costs)
    long, long_avg = a.side(1)
    short, short_avg = a.side(-1)
    profit = session.profit(price, rate, costs)
    net = long - short
    level = _break_even(price, rate, profit, net)
    covered, added = _history(session, costs)
    step = step_of(long, short, profit, covered, added)
    view = View(long, long_avg, short, short_avg, profit, a.realized - a.fees - a.tax, level, step, "")
    view.title, view.advice = _advice(session, view, price, rate)
    return view


def _advice(s: Session, v: View, price: float, rate: float) -> tuple:
    u = "通貨" if s.fx else "株"
    n = abs(v.net)
    move = n * rate  # 価格が1動いたときの損益
    step = "1" if s.fx else "1円"
    total = f"{v.profit:+,.0f}円"
    if v.step == 0:
        return "建玉はありません", [
            "まず少ない数で買い、下がったときにどうするかを先に決めておきます。"]
    if v.step == 1:
        if v.profit >= 0:
            return "買いを持っています", [
                "下がったときに、どの株価で売りを建てて守るかを先に決めておきます。"]
        return "買いが損になっています", [
            f"{step}下がるごとに、損が{move:,.0f}円増えます。",
            f"ここで同じ{v.long:,}{u}を売り建てると、損は約{-v.profit:,.0f}円で止まります。"
            "そのかわり、上がっても損は減らなくなります。"]
    if v.step == 2 and not v.net:
        return "損益が固定されています", [
            f"買いと売りが同じ数なので、上がっても下がっても全体の損益は {total} のままです。",
            f"下げを利益にするには、売りを買いより多くします（あと{s.unit:,}{u}から）。",
            "上がると見直したときは、売りを買い戻します。"]
    if v.step == 2:
        return "買いの一部を売りで守っています", [
            f"差し引きは買い{n:,}{u}です。{step}下がるごとに、損益は{move:,.0f}円悪くなります。",
            f"売りをあと{n:,}{u}増やすと、損益が動かなくなります。"]
    if v.step == 3:
        out = [f"差し引きは売り{n:,}{u}です。{step}下がるごとに{move:,.0f}円良くなり、上がると同じだけ悪くなります。",
               "底はその場では分かりません。買い戻す合図（例：終値が5日線を上に抜けた）を、先に決めておきます。"]
        if v.profit > 0:
            out.append(f"今日の終値ですべて決済すると、全体で約{total}です。")
        return "売りが主になっています", out
    if v.step == 6:
        return "全体の損益がプラスになりました", [
            f"今日の終値なら、全体で約{total}です。この手法では、ここで全部売ります。",
            "売れるのは次の日の始値なので、下がって始まると利益は減ります。"]
    rise = ""
    if v.break_even:
        gap = v.break_even - price
        rise = f"あと{price_text(s, gap)}{'' if s.fx else '円'}（{gap / price:+.1%}）上がると、全体の損益がゼロになります。"
    if v.step == 5:
        return "買い増しています", [
            t for t in (rise, f"下げ続けると、{step}ごとに損が{move:,.0f}円増えます。"
                        "どこでやめるかを、先に決めておきます。") if t]
    out = [rise, f"{step}下がるごとに、また損が{move:,.0f}円増えます。"]
    lower = _break_even(price, rate, v.profit, v.net + s.unit)
    if v.break_even and lower:
        out.append(f"今日の終値で{s.unit:,}{u}買い増せた場合、損益がゼロになる株価は "
                   f"{price_text(s, v.break_even)} から {price_text(s, lower)} に下がります。"
                   "そのかわり、下がったときの損も増えます。")
    return "売りを買い戻しました", [t for t in out if t]


def _next_fill(session: Session) -> str:
    """次に約定しそうな足。信用の金利はこの日までで数える（休日は土日だけを考える）。"""
    now = session.current_date
    if is_hourly(now) and (session.fx or now.hour < CLOSING_HOUR):
        return (now + dt.timedelta(hours=1)).isoformat()
    after = now + dt.timedelta(days=1)
    while after.weekday() > 4:
        after += dt.timedelta(days=1)
    return after.isoformat()


def preview(session: Session, order: int, mode: str, lots: Optional[list], price: float, rate: float,
            costs: Costs, credit: bool = False) -> View:
    """入力中の注文が、この価格で約定した場合の状態。元の記録は変えない。"""
    # 記録は書き換えないので、日ごとの判断の並びだけを新しくする（長い練習で deepcopy は遅い）
    s = dataclasses.replace(session, days=list(session.days))
    fee = 0.0 if s.fx else costs.fee(abs(order) * price)
    s.days.append(Day(s.current, order, fill_date=_next_fill(s), price=price, rate=rate, fee=fee,
                      mode=mode, lots=[list(x) for x in lots or []], credit=credit and not s.fx))
    return read(s, price, rate, costs)


def to_html(session: Session, view: View, after: Optional[View] = None, note: str = "",
            method: str = "", advise: bool = True) -> str:
    """練習パネルに出す文章。after は入力中の注文が約定した場合、method は手法の型の合図。

    advise が False なら、段階と助言を出さず、建玉の数字だけにする。
    """
    u = "通貨" if session.fx else "株"

    def side(qty: int, avg: float) -> str:
        return f"{qty:,}{u}" + (f"（平均 {price_text(session, avg)}）" if qty else "")

    def net(v: View) -> str:
        return "同数（0）" if not v.net and v.long else "なし" if not v.net else \
            f"{'買い' if v.net > 0 else '売り'} {abs(v.net):,}{u}"

    def level(v: View) -> str:
        return price_text(session, v.break_even) if v.break_even else "なし"

    color = "#d6303a" if view.profit > 0 else "#1f6fc4" if view.profit < 0 else "#555"
    steps = " ".join(
        f"<span style='background:#1f6fc4; color:white; font-weight:bold;'>&nbsp;{i} {name}&nbsp;</span>"
        if i == view.step else f"<span style='color:#888;'>{i} {name}</span>"
        for i, name in enumerate(STEPS, 1))
    rows = [("買い", side(view.long, view.long_avg)), ("売り", side(view.short, view.short_avg)),
            ("差し引き", f"<b>{net(view)}</b>"),
            ("全体の損益", f"<b style='color:{color};'>{view.profit:+,.0f}円</b>（うち確定 {view.realized:+,.0f}円）"),
            ("損益ゼロの株価", f"<b>{level(view)}</b>")]
    table = "<table cellspacing='0' cellpadding='1'>" + "".join(
        f"<tr><td style='color:#555; padding-right:10px;'>{k}</td><td>{v}</td></tr>" for k, v in rows) + "</table>"
    html = (f"<p style='margin:0 0 4px 0; font-size:11px;'>{steps}</p>"
            f"<p style='margin:0 0 2px 0; font-size:15px;'><b>{view.title}</b></p>") if advise else ""
    if after is not None:
        html += ("<p style='margin:0 0 3px 0; color:#8a5a00;'><b>この注文が今日の終値で約定すると</b><br>"
                 f"差し引き {net(view)} → {net(after)}、損益ゼロの株価 {level(view)} → {level(after)}</p>")
    html += method
    html += "".join(f"<p style='margin:0 0 3px 0;'>・{line}</p>" for line in view.advice if advise) + table
    if note:
        html += f"<p style='margin:4px 0 0 0; color:#555;'>{note}</p>"
    return html
