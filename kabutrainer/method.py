"""手法の型に照らして、合図が出たか、注文が型どおりかを調べる。

判断した日の終値までの値だけを使う。型そのもの (Method) は rules.py にある。画面 (Qt) には依存しない。
"""
from __future__ import annotations

import datetime as dt
from dataclasses import dataclass
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence

from . import position as ps
from .chart_data import ChartData
from .data.store import Bar
from .hourly import parse
from .practice import Costs, Session
from .rules import STEPS, Method, Series, Signal, condition

# 今の段階から、次に取りうる段階
NEXT = {0: (1,), 1: (2,), 2: (2, 3, 4), 3: (4,), 4: (5, 6, 2), 5: (5, 6), 6: (6,)}


@dataclass
class State:
    """ある日の終値の時点の建玉。"""

    step: int
    long: int
    long_avg: float
    short: int
    short_avg: float
    profit: float
    deposited: float
    unit: int


class Plan(NamedTuple):
    """次に取りうる行動の1つ。"""

    step: int
    order: int              # +買い / -売り
    met: Optional[bool]     # 合図が出たか。None は自分で判断するか、まだ計算できない


def states(session: Session, closes: Dict[str, float], dates: Sequence[str], costs: Costs,
           rate: Callable[[dt.date, bool], float]) -> Dict[str, State]:
    """dates の各日の状態。建玉が変わらない間は、口座の計算を使い回す。"""
    fills = sorted({d.fill_date for d in session.days if d.order and not d.rejected})
    money = sorted({d for d, _amount in session.deposits})
    flags, covered, added, long, short = {"": (False, False)}, False, False, 0, 0
    for date in fills:
        a = session.account(costs, date)
        covered, added = ps.progress(covered, added, (long, short), (a.side(1)[0], a.side(-1)[0]))
        long, short = a.side(1)[0], a.side(-1)[0]
        flags[date] = covered, added
    accounts: dict = {}
    out = {}
    for date in dates:
        filled = max((d for d in fills if d <= date), default="")
        key = filled, sum(d <= date for d in money)
        if key not in accounts:
            accounts[key] = session.account(costs, date)
        a = accounts[key]
        price, yen = closes[date], rate(parse(date), False)
        profit = a.equity(price, yen, session.fx) - a.deposited
        (long, long_avg), (short, short_avg) = a.side(1), a.side(-1)
        out[date] = State(ps.step_of(long, short, profit, *flags[filled]), long, long_avg, short, short_avg,
                          profit, a.deposited, session.unit)
    return out


def _met(signal: Optional[Signal], step: int, state: State, series: Series, i: int) -> Optional[bool]:
    if signal is None:
        return None
    if "total" in (signal.left, signal.right):
        a, b = (state.profit if key == "total" else float(series.get(key, n)[i])
                for key, n in ((signal.left, signal.left_n), (signal.right, signal.right_n)))
        return {"gt": a > b, "ge": a >= b, "lt": a < b, "le": a <= b,
                "cross_up": a > b, "cross_down": a < b}[signal.op]
    use_short = state.short and (step in (3, 4) or not state.long)
    qty, avg = (-state.short, state.short_avg) if use_short else (state.long, state.long_avg)
    return condition(signal, series, i, qty, avg)


def plans(method: Method, state: State, series: Series, i: int) -> List[Plan]:
    out = []
    for step in NEXT[state.step]:
        size = method.steps[step - 1].units * state.unit
        if step == 2 and state.short >= state.long or step == 6 and state.short:
            continue
        if step == 5 and state.long + size > method.max_units * state.unit:
            continue
        order = {4: state.short, 6: -state.long}.get(step, size if step in (1, 5) else -size)
        out.append(Plan(step, order, _met(method.steps[step - 1].signal, step, state, series, i)))
    return out


def must_stop(method: Method, state: State) -> bool:
    return bool(method.stop_loss and (state.long or state.short)
                and state.profit <= -state.deposited * method.stop_loss / 100)


def check(method: Method, state: State, order: int, mode: str, series: Series, i: int) -> List[str]:
    """型と違うところの文章。型どおりなら空。"""
    closing = bool(order) and (mode == "close" or not mode and bool(state.short if order > 0 else state.long))
    if must_stop(method, state):
        return [] if closing else [f"やめる条件（{method.stop_text}）に達しています"]
    options = plans(method, state, series, i)
    if not order:
        return [f"合図が出ています：{p.step} {STEPS[p.step - 1]}" for p in options if p.met]
    steps = ((4,) if closing else (1, 5)) if order > 0 else ((6,) if closing else (2, 3))
    fits = [p for p in options if p.step in steps]
    if not fits:
        return ["今の段階の型にない注文です"]
    if any(p.met is not False and p.order == order for p in fits):
        return []
    plan = next((p for p in fits if p.met is not False), fits[0])
    name = f"{plan.step} {STEPS[plan.step - 1]}"
    if plan.met is False:
        return [f"{name} の合図（{method.steps[plan.step - 1].signal.text}）が、まだ出ていません"]
    return [f"{name} の数が型と違います（型は {abs(plan.order):,}）"]


class Review(NamedTuple):
    state: State                # 今日の状態
    plans: List[Plan]           # 今日、次に取りうる行動
    stop: bool                  # やめる条件に達しているか
    today: List[str]            # 入力中の注文の、型と違うところ
    days: Dict[str, List[str]]  # 過去の日ごとの、型と違うところ


def review(session: Session, bars: Sequence[Bar], costs: Costs, method: Method, order: int = 0, mode: str = "",
           rate: Callable[[dt.date, bool], float] = lambda d, opening: 1.0, history: bool = True) -> Review:
    """bars は今の練習日まで。history が偽なら今日の分だけ調べる。"""
    series = Series(ChartData.from_bars(bars))
    index = {b.date.isoformat(): i for i, b in enumerate(bars)}
    closes = {b.date.isoformat(): b.close for b in bars}
    past = [d for d in session.days if d.date in index] if history else []
    now = bars[-1].date.isoformat()
    found = states(session, closes, [d.date for d in past] + [now], costs, rate)
    days = {d.date: check(method, found[d.date], d.order, d.mode, series, index[d.date]) for d in past}
    i, state = index[now], found[now]
    return Review(state, plans(method, state, series, i), must_stop(method, state),
                  check(method, state, order, mode, series, i), days)


def to_html(method: Method, result: Review, order: int, unit_name: str, advise: bool = True) -> str:
    """練習パネルに出す、今日の合図と注文の確認。advise が False なら、やめる条件の知らせだけ。"""
    lines = []
    if result.stop:
        lines.append(f"<b style='color:#d6303a;'>やめる条件（{method.stop_text}）に達しています</b>")
    for p in result.plans if advise else ():
        signal = method.steps[p.step - 1].signal
        mark = "<b style='color:#d6303a;'>合図が出ています</b>" if p.met else \
            "自分で判断" if signal is None else "計算できません" if p.met is None else "まだ"
        side = "買い" if p.order > 0 else "売り"
        lines.append(f"{p.step} {STEPS[p.step - 1]}（{side} {abs(p.order):,}{unit_name}）："
                     + (f"{signal.text} … " if signal else "") + mark)
    if order and advise:
        lines.append("<b style='color:#2c7a4b;'>この注文は型どおりです</b>" if not result.today else
                     f"<b style='color:#c0392b;'>型と違います：{'、'.join(result.today)}</b>")
    return "<div style='background:#eef5ff;'>" + "<br>".join(lines) + "</div>" if lines else ""
