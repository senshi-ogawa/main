"""売買の練習。口座の計算と記録。画面 (Qt) には依存しない。

1つの「取引」は1銘柄で、取引開始日から1日ずつ進める。判断した日の翌日の始値で約定する。
1時間足の練習では、1本ずつ進めて次の足の始値で約定し、日付の代わりに足の始まる時刻を記録する。
記録は日ごとの判断を持つだけで、現金や保有はそこから毎回計算し直す。

株の買いは代金を現金で受け払いする。株の新規売り（空売り）と為替は差金決済で、建てたときは
現金が動かず、決済した分の損益だけが現金になる。いずれもレバレッジは1倍まで。
同じ銘柄の買いと売り建ては、同時に持てる（両建て）。
"""
from __future__ import annotations

import datetime as dt
import json
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence

from .chart_data import ChartData
from .data.store import Bar
from .hourly import DAY, HOUR, NAMES, parse, shown, words
from .rules import NG, OK, Rulebook, Series, notes_text, violations

FORMAT_VERSION = 2   # 2: 1時間足の練習 (Session.interval)

# (代金の上限, 手数料)。上限を超えたら最後の段の金額。2026年10月に確認した参考値
FEE_PRESETS: Dict[str, List[List[int]]] = {
    "無料": [],
    "楽天証券 超割コース（現物・参考値）": [[50_000, 55], [500_000, 275], [1_000_000, 535]],
    "楽天証券 いちにち定額（参考値）": [[1_000_000, 0], [2_000_000, 2200]]
    + [[n * 1_000_000, 2200 + (n - 2) * 1100] for n in range(3, 31)],
}
TAX_RATE = 20.315


@dataclass
class Costs:
    tiers: List[List[float]] = field(default_factory=list)  # 空なら手数料なし
    tax: bool = False
    tax_rate: float = TAX_RATE
    # 為替のスプレッド。円の通貨ペアは「銭」、それ以外は pips
    spreads: Dict[str, float] = field(
        default_factory=lambda: {"USDJPY=X": 0.2, "EURJPY=X": 0.4})

    def fee(self, amount: float) -> float:
        for limit, fee in self.tiers:
            if amount <= limit:
                return fee
        return self.tiers[-1][1] if self.tiers else 0

    def half_spread(self, symbol: str) -> float:
        step = 0.01 if symbol.endswith("JPY=X") else 0.0001
        return self.spreads.get(symbol, 0.0) * step / 2


def load_costs(path: Path) -> Costs:
    try:
        return Costs(**json.loads(path.read_text(encoding="utf-8")))
    except (OSError, ValueError, TypeError):
        return Costs()


def save_costs(path: Path, costs: Costs) -> None:
    path.write_text(json.dumps(asdict(costs), ensure_ascii=False, indent=1), encoding="utf-8")


@dataclass
class Day:
    """1日分の判断。date に判断し、fill_date の始値で約定する。"""

    date: str
    order: int = 0          # +買い / -売り / 0 何もしない
    memo: str = ""
    fill_date: str = ""
    price: float = 0.0      # 約定価格（為替はスプレッド込み）
    rate: float = 1.0       # 約定日の、価格の通貨から円への換算
    fee: float = 0.0
    rejected: str = ""      # 約定しなかった理由
    mode: str = ""          # open 新規 / close 決済 / 空なら反対の建玉を先に決済して残りを新規
    lots: List[list] = field(default_factory=list)  # 決済する建玉の指定 [建てた日, 数量]

    @property
    def action(self) -> str:
        if not self.order:
            return "何もしない"
        side = "買い" if self.order > 0 else "売り"
        if self.mode == "open" and self.order < 0:
            return "新規売り"
        if self.mode == "close" and self.order > 0:
            return "買い戻し"
        return side


@dataclass
class Account:
    cash: float = 0.0
    qty: int = 0            # 為替の売り建ては負
    avg: float = 0.0        # 取得価格（円換算前）
    avg_rate: float = 1.0
    lots: List[list] = field(default_factory=list)  # [建てた日, 数量(売り建ては負), 価格, 換算]
    realized: float = 0.0   # 手数料・税金を引く前の実現損益
    fees: float = 0.0
    tax: float = 0.0
    deposited: float = 0.0

    def side(self, sign: int) -> tuple:
        """買い (+1) か売り建て (-1) の (数量, 平均の取得価格)。数量は正の数。"""
        lots = [lot for lot in self.lots if lot[1] * sign > 0]
        qty = sum(abs(lot[1]) for lot in lots)
        return qty, (sum(abs(lot[1]) * lot[2] for lot in lots) / qty if qty else 0.0)

    def unrealized(self, price: float, rate: float = 1.0, fx: bool = False,
                   sign: int = 0) -> float:
        """含み損益。sign を指定すると、買いか売り建ての片方だけ。"""
        return sum(qty * ((price - cost) * rate if fx else price * rate - cost * cost_rate)
                   for _date, qty, cost, cost_rate in self.lots if not sign or qty * sign > 0)

    def equity(self, price: float, rate: float = 1.0, fx: bool = False) -> float:
        if fx:
            return self.cash + self.unrealized(price, rate, fx)
        return (self.cash + self.side(1)[0] * price * rate
                + self.unrealized(price, rate, sign=-1))


class Shortage(NamedTuple):
    """資金不足の内訳（円）。"""

    need: float
    free: float
    most: int       # 今の資金で注文できる最大の数量


@dataclass
class Session:
    symbol: str
    code: str
    name: str
    kind: str               # stock / fx
    unit: int
    start: str
    current: str
    days: List[Day] = field(default_factory=list)
    deposits: List[list] = field(default_factory=list)  # [日付, 金額]
    ended: str = ""         # 取引終了日
    final_price: float = 0.0
    final_rate: float = 1.0
    method: str = ""        # 使っている手法の型の id
    interval: str = DAY     # 何の足で進めるか
    undone: int = 0         # 「1日戻る」を使った回数
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    version: int = FORMAT_VERSION

    @property
    def fx(self) -> bool:
        return self.kind == "fx"

    @property
    def hourly(self) -> bool:
        return self.interval == HOUR

    @property
    def current_date(self) -> dt.date:
        """練習日。1時間足の練習では dt.datetime で、その足が終わった時点を指す。"""
        return parse(self.current)

    def deposit(self, amount: float) -> None:
        if amount <= 0:
            raise ValueError("入金額は1円以上にしてください。")
        self.deposits.append([self.current, amount])

    def account(self, costs: Costs, upto: str = "9999") -> Account:
        """入金と約定を日付順にたどって、upto の日の時点の口座を作る。"""
        a = Account()
        events = [(d, 0, amount) for d, amount in self.deposits]
        events += [(d.fill_date, 1, d) for d in self.days if d.order and not d.rejected]
        for date, kind, item in sorted(events, key=lambda e: e[:2]):
            if date > upto:
                break
            if kind == 0:
                a.cash += item
                a.deposited += item
            else:
                _apply(a, item, self.fx, costs)
        return a

    def check_order(self, order: int) -> None:
        """注文を入れる時点で分かる誤り。"""
        if order % self.unit:
            raise ValueError(f"数量は{self.unit:,}の倍数にしてください。")

    def advance(self, bars: Sequence[Bar], order: int, memo: str, costs: Costs,
                rate: Callable[[dt.date, bool], float] = lambda d, opening: 1.0,
                lots: Optional[List[list]] = None, mode: str = "") -> Day:
        """翌日へ進む。lots は決済する建玉の指定で、省略すると古い順。mode は Day.mode。"""
        if self.ended:
            raise ValueError("この取引は終了しています。")
        self.check_order(order)
        today = self.current_date
        nxt = next((b for b in bars if b.date > today), None)
        if nxt is None:
            raise ValueError("これより先の株価データがありません。「取引を終了」してください。")
        day = Day(self.current, order, memo.strip(), mode=mode if order else "")
        if order and mode == "close":
            held = self.account(costs, self.current).side(-1 if order > 0 else 1)[0]
            if abs(order) > held:
                raise ValueError("指定した分の保有が足りません。")
        if order and lots and mode != "open":
            self._check_lots(order, lots, costs)
            day.lots = [[date, int(qty)] for date, qty in lots if qty]
        if order:
            day.fill_date = nxt.date.isoformat()
            half = costs.half_spread(self.symbol) if self.fx else 0.0
            day.price = nxt.open + (half if order > 0 else -half)
            day.rate = rate(nxt.date, True)
            if not self.fx:
                day.fee = costs.fee(abs(order) * day.price)
            day.rejected = self._reject_reason(day, costs)
        self.days.append(day)
        self.current = nxt.date.isoformat()
        return day

    def _check_lots(self, order: int, lots: List[list], costs: Costs) -> None:
        held = {date: qty for date, qty, _price, _rate in self.account(costs, self.current).lots}
        for date, qty in lots:
            if qty % self.unit or qty < 0:
                raise ValueError(f"数量は{self.unit:,}の倍数にしてください。")
            if qty and (held.get(date, 0) * order >= 0 or qty > abs(held[date])):
                raise ValueError("指定した分の保有が足りません。")
        if sum(qty for _date, qty in lots) != abs(order):
            raise ValueError("指定した数量の合計が、注文の数量と違います。")

    def back(self) -> Day:
        """1日戻る。直前の日の判断と約定を取り消す。"""
        if self.ended:
            raise ValueError("この取引は終了しています。")
        if not self.days:
            raise ValueError("練習を始めたところより前には戻れません。")
        day = self.days.pop()
        self.current = day.date
        for deposit in self.deposits:  # 戻る前に入れたお金は残す
            deposit[0] = min(deposit[0], self.current)
        self.undone += 1
        return day

    def shortage(self, order: int, mode: str, price: float, rate: float, costs: Costs) -> Optional[Shortage]:
        """この価格で約定すると資金が足りないなら、その内訳。足りるか、新しく建てる分がなければ None。"""
        a = self.account(costs, self.current)
        opposite = a.side(-1 if order > 0 else 1)[0]
        closing = 0 if mode == "open" else min(abs(order), opposite)
        if abs(order) == closing:
            return None
        if self.fx:
            held = sum(abs(lot[1]) for lot in a.lots) - closing
            free = a.equity(price, rate, True) - held * price * rate
        else:
            free = a.cash - sum(-qty * cost * cost_rate for _d, qty, cost, cost_rate in a.lots if qty < 0)

        def need(qty: int) -> float:
            return (qty - closing) * price * rate + (0.0 if self.fx else costs.fee(qty * price))

        if need(abs(order)) <= free:
            return None
        most = closing + max(0, int(free / (price * rate)))
        most -= most % self.unit
        while most > closing and need(most) > free:  # 手数料の分
            most -= self.unit
        return Shortage(need(abs(order)), max(0.0, free), max(0, most))

    def _reject_reason(self, day: Day, costs: Costs) -> str:
        if not self.fx and day.order < 0 and day.mode != "open":
            held = self.account(costs, self.current).side(1)[0]
            return "保有している株数を超えて売れません" if -day.order > held else ""
        if self.shortage(day.order, day.mode, day.price, day.rate, costs) is None:
            return ""
        if self.fx:
            return "資金が足りません（レバレッジは1倍です）"
        return "資金が足りません（現金の不足）" if day.order > 0 else "資金が足りません（空売りの担保にする現金の不足）"

    def finish(self, price: float, rate: float = 1.0) -> None:
        self.ended, self.final_price, self.final_rate = self.current, price, rate

    def profit(self, price: float, rate: float, costs: Costs) -> float:
        a = self.account(costs)
        return a.equity(price, rate, self.fx) - a.deposited

    # --- 保存 ---

    def to_dict(self) -> dict:
        out = asdict(self)
        if not self.hourly:  # 日足の練習は、前の版のアプリでも開けるようにする
            out.pop("interval")
            out["version"] = 1
        return out

    @classmethod
    def from_dict(cls, data: dict) -> "Session":
        if data.get("version", 0) > FORMAT_VERSION:
            raise ValueError("新しい版のアプリで作られた記録です。アプリを更新してください。")
        values = {**data, "version": FORMAT_VERSION}
        values["days"] = [Day(**d) for d in values.get("days", [])]
        if not str(values.get("id", "")).isalnum():  # ファイル名に使うので英数字だけ
            raise ValueError("記録ファイルの形式が違います。")
        return cls(**values)


def _apply(a: Account, day: Day, fx: bool, costs: Costs) -> None:
    order, price, rate = day.order, day.price, day.rate
    left = abs(order)
    closed = False
    # 反対売買は、指定された建玉から (残りは古い順に) 決済する
    opposite = [] if day.mode == "open" else [
        lot for lot in a.lots if (lot[1] > 0) != (order > 0)]
    chosen = dict(day.lots)
    picks = [(lot, chosen[lot[0]]) for lot in opposite if lot[0] in chosen]
    for lot, wanted in picks + [(lot, left) for lot in opposite]:
        qty = min(left, wanted, abs(lot[1]))
        if not qty:
            continue
        sign = 1 if lot[1] > 0 else -1
        if fx:
            gain = sign * qty * (price - lot[2]) * rate
        else:
            gain = sign * qty * (price * rate - lot[2] * lot[3])
        if fx or sign < 0:  # 差金決済は損益だけ。株の買いは売った代金が戻る
            a.cash += gain
        else:
            a.cash += qty * price * rate
        a.realized += gain
        lot[1] -= sign * qty
        left -= qty
        closed = True
    a.lots = [lot for lot in a.lots if lot[1]]
    if left and day.mode != "close":
        a.lots.append([day.fill_date, left if order > 0 else -left, price, rate])
        if not fx and order > 0:
            a.cash -= left * price * rate
    a.cash -= day.fee
    a.fees += day.fee
    a.qty = sum(lot[1] for lot in a.lots)
    cost = sum(lot[1] * lot[2] for lot in a.lots)
    a.avg = cost / a.qty if a.qty else 0.0
    a.avg_rate = sum(lot[1] * lot[2] * lot[3] for lot in a.lots) / cost if cost else 1.0
    if costs.tax and closed:  # 取引の中の利益と損失は通算する
        due = max(0.0, (a.realized - a.fees) * costs.tax_rate / 100)
        a.cash -= due - a.tax
        a.tax = due


class SessionFiles:
    """取引ごとに1ファイル。"""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)
        self.current_file = folder / "current"

    def save(self, session: Session) -> None:
        path = self.folder / f"{session.id}.json"
        temp = path.with_suffix(".tmp")
        temp.write_text(json.dumps(session.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(path)

    def load_all(self) -> List[Session]:
        out = []
        for path in sorted(self.folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                out.append(Session.from_dict(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError, TypeError):
                continue
        return out

    def exists(self, session_id: str) -> bool:
        return (self.folder / f"{session_id}.json").exists()

    def set_current(self, session: Optional[Session]) -> None:
        self.current_file.write_text(session.id if session else "", encoding="utf-8")

    def current(self) -> Optional[Session]:
        try:
            wanted = self.current_file.read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return next((s for s in self.load_all() if s.id == wanted), None)


def holdings_text(a: Account) -> str:
    parts = []
    for sign, label in ((1, "買い"), (-1, "売り建て")):
        qty, avg = a.side(sign)
        if qty:
            parts.append(f"{label} {qty:,}（取得 {avg:,.5g}）")
    return "／".join(parts)


def judge(session: Session, bars: Sequence[Bar], costs: Costs, book: Rulebook,
          pending: Optional[int] = None,
          rate: Callable[[dt.date, bool], float] = lambda d, opening: 1.0,
          pending_mode: str = "") -> dict:
    """日付ごとの、破っている条件式ルールの一覧。pending は今日の入力中の注文。

    条件式のルールがなければ空の辞書。
    """
    if not any(r.enabled for r in book.rules) or not bars:
        return {}
    series = Series(ChartData.from_bars(bars))
    index = {b.date.isoformat(): i for i, b in enumerate(bars)}
    orders = [(d.date, d.order) for d in session.days]
    modes = {d.date: d.mode for d in session.days}
    if pending is not None:
        orders.append((session.current, pending))
    out = {}
    for date, order in orders:
        if date in index:
            a = session.account(costs, date)
            mode = pending_mode if date == session.current and pending is not None \
                else modes.get(date, "")
            out[date] = violations(book.rules, series, index[date], order, a.side(1), a.side(-1),
                                   a.cash, rate(parse(date), False), mode)
    return out


def export_text(session: Session, bars: Sequence[Bar], costs: Costs,
                book: Optional[Rulebook] = None, with_notes: bool = False,
                rate_of: Callable[[dt.date, bool], float] = lambda d, opening: 1.0) -> str:
    """AIに貼り付けて評価してもらうための文章。"""
    end = session.ended or session.current
    upto = [b for b in bars if session.start <= b.date.isoformat() <= end]
    price = session.final_price if session.ended else upto[-1].close
    rate = session.final_rate
    a = session.account(costs)
    lines = [
        "この取引を評価してください。", "",
        f"銘柄: {session.code} {session.name}",
        f"取引開始日: {shown(session.start)}",
        f"取引終了日: {shown(session.ended) if session.ended else f'（練習中。{shown(session.current)} まで）'}",
        "入金: " + "、".join(f"{shown(d)} に {v:,.0f}円" for d, v in session.deposits),
        f"使った足: {NAMES[session.interval]}",
        "約定は、判断した足の次の足の始値です。時刻は足が始まる時刻です。" if session.hourly
        else "約定は、判断した日の翌日の始値です。",
        f"「{'1時間戻る' if session.hourly else '1日戻る'}」を使った回数: {session.undone}", "",
    ]
    book = book or Rulebook()
    judged = judge(session, [b for b in bars if b.date.isoformat() <= end], costs, book, rate=rate_of)
    active = [r.text for r in book.rules if r.enabled]
    if book.text.strip() or active:
        lines += ["## 自分の取引ルール"]
        if book.text.strip():
            lines += [book.text.strip()]
        lines += [f"- {words(t, session.hourly)}（条件式）" for t in active] + [""]
    method = book.find_method(session.method)
    if method:
        lines += ["## 手法の型", words(method.as_text(), session.hourly), ""]
    lines += ["## 足ごとの判断" if session.hourly else "## 日ごとの判断"]
    for d in session.days:
        text = f"{shown(d.date)} {d.action}"
        if d.order:
            text += f" {abs(d.order):,} → {shown(d.fill_date)} に {d.price:,.5g}で約定" if not d.rejected \
                else f" {abs(d.order):,} → 約定せず（{d.rejected}）"
        if d.lots:
            text += " ／決済した建玉: " + "、".join(f"{shown(date)}分 {qty:,}" for date, qty in d.lots)
        if d.memo:
            text += f" ／理由: {d.memo}"
        if d.date in judged:
            broken = judged[d.date]
            text += f" ／{NG}: {words('、'.join(broken), session.hourly)}" if broken else f" ／{OK}"
        lines.append(text)
    lines += ["", "## この期間の値動き（日付,始値,高値,安値,終値,出来高）"]
    lines += [f"{b.date.isoformat()},{b.open:g},{b.high:g},{b.low:g},{b.close:g},{b.volume}" for b in upto]
    lines += [
        "", "## 結果",
        "保有: " + (holdings_text(a) + f"（評価価格 {price:,.5g}）" if a.lots else "なし"),
        f"実現損益: {a.realized:+,.0f}円 ／ 含み損益: {a.unrealized(price, rate, session.fx):+,.0f}円",
        f"手数料: {a.fees:,.0f}円 ／ 税金: {a.tax:,.0f}円",
        f"最終の損益: {session.profit(price, rate, costs):+,.0f}円",
    ]
    if with_notes and book.notes:
        lines += ["", "次のコツ帳の内容を、評価の観点にしてください。", "", notes_text(book.notes).rstrip()]
    return "\n".join(lines) + "\n"
