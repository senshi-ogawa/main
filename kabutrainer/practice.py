"""売買の練習。口座の計算と記録。画面 (Qt) には依存しない。

1つの「取引」は1銘柄で、取引開始日から1日ずつ進める。判断した日の翌日の始値で約定する。
1時間足の練習では、1本ずつ進めて次の足の始値で約定し、日付の代わりに足の始まる時刻を記録する。
記録は日ごとの判断を持つだけで、現金や保有はそこから毎回計算し直す。

予約注文（指値・逆指値）は、置いた日より後の足で値段に届くと、その足の中で約定する。
足を1本進めるたびに、その足の始値・高値・安値だけで判定するので、先の値動きは使わない。

株の現物買いは代金を現金で受け払いする。株の信用取引（信用買い・信用売り）と為替は差金決済で、
建てたときは現金が動かず、決済した分の損益だけが現金になる。
信用取引は、建玉の代金の委託保証金率（ふつう30%。約3.3倍）の保証金で建てられ、決済するときに
信用買いは買方金利、信用売りは貸株料を、建てていた日数の分だけ払う。為替のレバレッジは1倍まで。
同じ銘柄の買いと売り建ては、同時に持てる（両建て）。現物と信用の買いも、別の建玉として同時に持てる。
"""
from __future__ import annotations

import bisect
import datetime as dt
import json
import math
import uuid
from dataclasses import asdict, dataclass, field, fields, replace
from fractions import Fraction
from pathlib import Path
from typing import Callable, Dict, List, NamedTuple, Optional, Sequence

from .chart_data import ChartData
from .data.store import Bar
from .hourly import DAY, HOUR, NAMES, parse, shown, words
from .rules import NG, OK, Rulebook, Series, notes_text, violations

BASIS = 5            # 株式分割に気づくために、終値を覚えておく足の数
FORMAT_VERSION = 6   # 2: 1時間足の練習 (Session.interval)  3: 予約注文 (Session.reserves)  4: 信用取引 (credit)  5, 6: 株式分割の目印 (Session.basis)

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
    # 信用取引。大手ネット証券の制度信用の標準的な値（2027年1月）
    margin_rate: float = 30.0       # 委託保証金率 (%)。建てるのに要る保証金
    margin_min: float = 300_000     # 信用で新しく建てるのに要る、最低の保証金 (円)
    margin_keep: float = 20.0       # 最低の保証金維持率 (%)。下回ると追証
    buy_interest: float = 2.8       # 信用買いの買方金利 (年 %)
    short_fee: float = 1.15         # 信用売りの貸株料 (年 %)

    def fee(self, amount: float) -> float:
        for limit, fee in self.tiers:
            if amount <= limit:
                return fee
        return self.tiers[-1][1] if self.tiers else 0

    def carry(self, long: bool, amount: float, days: int) -> float:
        """信用の建玉を days 日持った金利か貸株料 (円)。amount は建てた代金。"""
        return amount * (self.buy_interest if long else self.short_fee) / 100 * days / 365

    def half_spread(self, symbol: str) -> float:
        step = 0.01 if symbol.endswith("JPY=X") else 0.0001
        return self.spreads.get(symbol, 0.0) * step / 2


def usable_tier(limit: float, fee: float) -> bool:
    """手数料の表の1行として使えるか。nan や無限大、マイナスは使えない。"""
    return 0 <= limit < float("inf") and 0 <= fee < float("inf")


def costs_from_dict(data) -> Costs:
    """保存した手数料の設定。形が違えば ValueError。使えない行は除く（前の版では保存できた）。"""
    if not isinstance(data, dict):
        raise ValueError("手数料の設定の形式が違います。")
    costs = Costs(**data)
    number = lambda v: type(v) in (int, float) and math.isfinite(v)
    plain = lambda v: type(v) in (int, float)
    if not isinstance(costs.tiers, list) or not all(
            isinstance(t, list) and len(t) == 2 and all(map(plain, t)) for t in costs.tiers) \
            or not isinstance(costs.tax, bool) or not number(costs.tax_rate) \
            or not isinstance(costs.spreads, dict) or not all(map(number, costs.spreads.values())):
        raise ValueError("手数料の設定の形式が違います。")
    costs.tiers = [t for t in costs.tiers if usable_tier(*t)]
    return costs


def load_costs(path: Path) -> Costs:
    try:
        return costs_from_dict(json.loads(path.read_text(encoding="utf-8")))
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
    credit: bool = False    # 株の信用取引（信用買い・信用売りと、その返済）

    @property
    def action(self) -> str:
        return order_name(self.order, self.mode, self.credit)


def order_name(order: int, mode: str, credit: bool) -> str:
    """注文の呼び名。買い・売り・信用買い・返済売り・信用売り・買い戻しなど。"""
    if not order:
        return "何もしない"
    if order > 0:
        if mode == "close":
            return "買い戻し"
        return "信用買い" if credit and mode == "open" else "買い"
    if mode == "open":
        return "信用売り" if credit else "新規売り"
    if credit:
        return "返済売り"
    return "売り"


@dataclass
class Account:
    cash: float = 0.0
    # [建てた日, 数量(売り建ては負), 価格, 換算, 信用か]。株の売り建ては、いつも信用の建玉
    lots: List[list] = field(default_factory=list)
    realized: float = 0.0   # 手数料・税金を引く前の実現損益
    fees: float = 0.0
    tax: float = 0.0
    deposited: float = 0.0
    interest: float = 0.0   # 払った信用の金利と貸株料

    @property
    def qty(self) -> int:
        """差し引きの数量。売り建ては負。"""
        return sum(lot[1] for lot in self.lots)

    @property
    def avg(self) -> float:
        """取得価格（円換算前）。"""
        qty = self.qty
        return sum(lot[1] * lot[2] for lot in self.lots) / qty if qty else 0.0

    def side(self, sign: int, credit: Optional[bool] = None) -> tuple:
        """買い (+1) か売り建て (-1) の (数量, 平均の取得価格)。数量は正の数。

        credit を指定すると、現物 (False) か信用 (True) の建玉だけ。
        """
        lots = [lot for lot in self.lots if lot[1] * sign > 0
                and (credit is None or bool(lot[4]) == credit)]
        qty = sum(abs(lot[1]) for lot in lots)
        return qty, (sum(abs(lot[1]) * lot[2] for lot in lots) / qty if qty else 0.0)

    def unrealized(self, price: float, rate: float = 1.0, fx: bool = False,
                   sign: int = 0, margin: bool = False) -> float:
        """含み損益。sign を指定すると、買いか売り建ての片方だけ。margin なら差金決済の建玉だけ。"""
        return sum(lot[1] * ((price - lot[2]) * rate if fx else price * rate - lot[2] * lot[3])
                   for lot in self.lots if (not sign or lot[1] * sign > 0)
                   and (not margin or fx or lot[4] or lot[1] < 0))

    def equity(self, price: float, rate: float = 1.0, fx: bool = False) -> float:
        if fx:
            return self.cash + self.unrealized(price, rate, fx)
        held = sum(lot[1] for lot in self.lots if lot[1] > 0 and not lot[4])  # 現物の株数
        return self.cash + held * price * rate + self.unrealized(price, rate, margin=True)

    def margin(self, price: float, rate: float = 1.0) -> "Margin":
        """株の信用取引の保証金。現物株は保証金に数えず、含み損だけを引く（含み益は足さない）。"""
        lots = [lot for lot in self.lots if lot[4] or lot[1] < 0]
        value = sum(abs(lot[1]) * lot[2] * lot[3] for lot in lots)
        loss = min(0.0, self.unrealized(price, rate, margin=True))
        return Margin(value, self.cash + loss)


LIMIT, STOP = "limit", "stop"
RESERVE_KINDS = {LIMIT: "指値", STOP: "逆指値"}


@dataclass
class Reserve:
    """予約注文。指値は今より有利な値段、逆指値は不利な値段（損切りや、上抜けを追う買い）で約定する。

    約定するまで何日でも残る。取り消すか、約定するか、決済する建玉がなくなると終わる。
    """

    placed: str             # 置いた日（練習日）
    order: int              # +買い / -売り
    kind: str               # LIMIT / STOP
    price: float            # 指定した値段
    mode: str = "open"      # open 新規 / close 決済
    memo: str = ""
    fill_date: str = ""
    fill_price: float = 0.0  # 約定価格（窓を開けたら始値。為替はスプレッド込み）
    rate: float = 1.0
    fee: float = 0.0
    rejected: str = ""
    cancelled: str = ""     # 終わった日
    why: str = ""           # 終わった理由
    seq: int = 0            # 同じ足の中で約定した順
    id: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    credit: bool = False    # 株の信用取引

    @property
    def waiting(self) -> bool:
        return not self.fill_date and not self.cancelled

    @property
    def action(self) -> str:
        name = RESERVE_KINDS.get(self.kind, "")
        what = order_name(self.order, self.mode, self.credit)
        return f"{name}{what}" if what in ("買い", "売り") else f"{name}の{what}"

    def touched(self, bar: Bar) -> Optional[float]:
        """この足で値段に届けば、約定する値段。始値がすでに越えていれば始値。"""
        up = (self.order > 0) == (self.kind == STOP)  # 上がって届く注文か
        if up:
            return max(bar.open, self.price) if bar.high >= self.price else None
        return min(bar.open, self.price) if bar.low <= self.price else None

    def as_day(self) -> "Day":
        return Day(self.placed, self.order, self.memo, self.fill_date, self.fill_price, self.rate,
                   self.fee, self.rejected, self.mode, credit=self.credit)


class Accounts:
    """日付ごとの口座。at で、その日が終わった時点のものを返す（読むだけで、変えない）。"""

    def __init__(self) -> None:
        self.dates: List[str] = []
        self.items: List[Account] = []

    def add(self, date: str, account: Account) -> None:
        self.dates.append(date)
        self.items.append(account)

    def at(self, date: str) -> Account:
        n = bisect.bisect_right(self.dates, date)
        return self.items[n - 1] if n else Account()


class Margin(NamedTuple):
    """信用の建玉の代金と、受け入れている保証金 (円)。"""

    value: float
    deposit: float

    @property
    def ratio(self) -> Optional[float]:
        """保証金維持率 (%)。信用の建玉がなければ None。"""
        return self.deposit / self.value * 100 if self.value else None

    def free(self, rate: float) -> float:
        """委託保証金率 rate (%) で、新しい注文に使える保証金（信用の余力）。"""
        return self.deposit - self.value * rate / 100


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
    reserves: List[Reserve] = field(default_factory=list)  # 予約注文。置いた順
    basis: list = field(default_factory=list)  # 直近の [足の日付, そのときの終値]。後で株価と比べ、株式分割に気づくため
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

    def account(self, costs: Costs, upto: str = "9999", before: Optional[tuple] = None) -> Account:
        """入金と約定を日付順にたどって、upto の日の時点の口座を作る。

        同じ足の中は、入金、始値で約定した注文、予約注文の順。before は (日付, 順番, 番号) で、
        それより前の出来事だけを数える。
        """
        a = Account()
        for date, kind, seq, item in self._events():
            if date > upto or (before is not None and (date, kind, seq) >= before):
                break
            self._book(a, kind, item, costs)
        return a

    def accounts(self, costs: Costs) -> "Accounts":
        """練習の全部の日の口座。日ごとに account を呼ぶと、長い練習で遅くなるので、1回で作る。"""
        a, out = Account(), Accounts()
        events = self._events()
        for n, (date, kind, _seq, item) in enumerate(events):
            self._book(a, kind, item, costs)
            if n + 1 == len(events) or events[n + 1][0] != date:
                out.add(date, replace(a, lots=[list(lot) for lot in a.lots]))
        return out

    def _events(self) -> list:
        """入金と約定を (日付, 順番, 番号, 中身) で、起きた順に。"""
        events = [(d, 0, 0, amount) for d, amount in self.deposits]
        events += [(d.fill_date, 1, 0, d) for d in self.days if d.order and not d.rejected]
        events += [(r.fill_date, 2, r.seq, r.as_day()) for r in self.reserves
                   if r.fill_date and not r.rejected]
        return sorted(events, key=lambda e: e[:3])

    def _book(self, a: Account, kind: int, item, costs: Costs) -> None:
        if kind == 0:
            a.cash += item
            a.deposited += item
        else:
            _apply(a, item, self.fx, costs)

    def closable(self, a: Account, order: int, credit: bool = False) -> int:
        """order で決済できる反対側の建玉の数量。株の売りは、現物か信用の買いの片方だけ。"""
        if order > 0 or self.fx:
            return a.side(-1 if order > 0 else 1)[0]
        return a.side(1, credit)[0]

    def check_order(self, order: int) -> None:
        """注文を入れる時点で分かる誤り。"""
        if order % self.unit:
            raise ValueError(f"数量は{self.unit:,}の倍数にしてください。")

    def advance(self, bars: Sequence[Bar], order: int, memo: str, costs: Costs,
                rate: Callable[[dt.date, bool], float] = lambda d, opening: 1.0,
                lots: Optional[List[list]] = None, mode: str = "", credit: bool = False) -> Day:
        """翌日へ進む。lots は決済する建玉の指定で、省略すると古い順。mode と credit は Day のもの。"""
        if self.ended:
            raise ValueError("この取引は終了しています。")
        self.check_order(order)
        nxt = _next_bar(bars, self.current_date)
        if nxt is None:
            raise ValueError("これより先の株価データがありません。「取引を終了」してください。")
        credit = bool(order and not self.fx and (credit or (order < 0 and mode == "open")))  # 株の空売りは信用
        day = Day(self.current, order, memo.strip(), mode=mode if order else "", credit=credit)
        if order and mode == "close":
            if abs(order) > self.closable(self.account(costs, self.current), order, credit):
                raise ValueError("指定した分の保有が足りません。")
        if order and lots and mode != "open":
            self._check_lots(order, lots, costs, credit)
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
        self.basis = ([x for x in self.basis if x[0] < self.current] + [[self.current, nxt.close]])[-BASIS:]
        self._fill_reserves(nxt, costs, rate)
        return day

    # --- 予約注文 ---

    def place(self, order: int, kind: str, price: float, mode: str, costs: Costs,
              memo: str = "", credit: bool = False) -> Reserve:
        """予約注文を置く。次の足から約定を調べる。"""
        if self.ended:
            raise ValueError("この取引は終了しています。")
        if not order:
            raise ValueError("数量を入れてください。")
        self.check_order(order)
        if kind not in RESERVE_KINDS:
            raise ValueError("指値か逆指値を選んでください。")
        if not price > 0:
            raise ValueError("値段は0より大きくしてください。")
        credit = bool(not self.fx and (credit or (order < 0 and mode == "open")))
        if mode == "close":
            if abs(order) > self.closable(self.account(costs, self.current), order, credit):
                raise ValueError("指定した分の保有が足りません。")
        elif mode != "open":
            raise ValueError("新規か決済かを選んでください。")
        r = Reserve(self.current, order, kind, float(price), mode, memo.strip(), credit=credit)
        self.reserves.append(r)
        return r

    def cancel(self, reserve_id: str) -> None:
        r = next((r for r in self.reserves if r.id == reserve_id and r.waiting), None)
        if r is None:
            raise ValueError("その予約注文は、もう終わっています。")
        r.cancelled, r.why = self.current, "取り消し"

    def fills(self) -> List[Day]:
        """約定したすべての注文（予約注文を含む）を、約定した順に。"""
        out = [(d.fill_date, 1, 0, d) for d in self.days if d.order and not d.rejected]
        out += [(r.fill_date, 2, r.seq, r.as_day()) for r in self.reserves if r.fill_date and not r.rejected]
        return [e[3] for e in sorted(out, key=lambda e: e[:3])]

    def waiting(self) -> List[Reserve]:
        return [r for r in self.reserves if r.waiting]

    def settled_on(self, date: str) -> List[Reserve]:
        """date の足で、約定したか、約定しなかったか、終わった予約注文。"""
        return [r for r in self.reserves if date in (r.fill_date, r.cancelled) and r.placed < date]

    def _fill_reserves(self, bar: Bar, costs: Costs,
                       rate: Callable[[dt.date, bool], float]) -> None:
        """進んだ足で、値段に届いた予約注文を約定させる。

        始値ですでに越えていた注文を先に、同じ足で損切りと利確の両方に届いたときは、損切り（逆指値）を先にする。
        """
        date = bar.date.isoformat()
        hits = []
        for n, r in enumerate(self.reserves):
            price = r.touched(bar) if r.waiting and r.placed < date else None
            if price is not None:
                hits.append((0 if price == bar.open else 1, 0 if r.kind == STOP else 1, n, price, r))
        seq = 0
        for *_key, price, r in sorted(hits, key=lambda h: h[:3]):
            if not r.waiting:
                continue
            a = self.account(costs, before=(date, 2, seq))
            if r.mode == "close":
                held = self.closable(a, r.order, r.credit)
                if not held:
                    r.cancelled, r.why = date, "決済する建玉がなくなりました"
                    continue
            half = costs.half_spread(self.symbol) if self.fx else 0.0
            r.fill_date, r.seq = date, seq
            r.fill_price = price + (half if r.order > 0 else -half)
            r.rate = rate(bar.date, True)
            r.fee = 0.0 if self.fx else costs.fee(abs(r.order) * r.fill_price)
            if r.mode == "close" and abs(r.order) > held:
                r.rejected = "決済する建玉が足りません"
            else:
                r.rejected = self._reject_reason(r.as_day(), costs, a)
            seq += 1
        # 決済する建玉がなくなった予約注文は、残しておいても約定しないので終わらせる
        a = self.account(costs, date)
        for r in self.reserves:
            if r.waiting and r.mode == "close" and not self.closable(a, r.order, r.credit):
                r.cancelled, r.why = date, "決済する建玉がなくなりました"

    def run(self, bars: Sequence[Bar], costs: Costs, stop: Callable[["Session"], str],
            most: int, rate: Callable[[dt.date, bool], float] = lambda d, opening: 1.0) -> tuple:
        """「何もしない」で1本ずつ進め、stop が理由を返したところで止まる。(進んだ本数, 理由)。

        stop には、進んだ足までの株価しか渡さない。most 本進んだら止まる。
        """
        count = 0
        while count < most:
            if _next_bar(bars, self.current_date) is None:
                return count, "これより先の株価データがありません"
            self.advance(bars, 0, "", costs, rate)
            count += 1
            reason = stop(self)
            if reason:
                return count, reason
        return count, f"{most:,}本進みました"

    def split_since(self, price_at: Callable[[str], Optional[Bar]]) -> Optional[Fraction]:
        """記録した後に株式分割で株価が直されていたら、株数が何倍になったか。なければ None。

        price_at は、その日付の今の足。1日だけの株価の訂正を分割とみなさないよう、何日分かを比べる。
        """
        if self.fx or self.ended:
            return None
        now = [(close, price_at(date)) for date, close in self.basis]
        ratios = sorted(old / bar.close for old, bar in now if bar is not None and old > 0 and bar.close > 0)
        if len(ratios) >= 3:
            middle = ratios[len(ratios) // 2]
            agree = sum(abs(r / middle - 1) < 0.001 for r in ratios)
            return split_ratio(middle, 1, (10, 20, 100), 0.001) if agree >= 0.6 * len(ratios) else None
        # 前の版の記録には、目印がないか1日分だけ。約定した始値でも確かめる
        fills = [(d.price, price_at(d.fill_date)) for d in self.days if d.order and d.price > 0]
        ratios += [old / bar.open for old, bar in fills if bar is not None and bar.open > 0]
        found = {split_ratio(r, 1) for r in ratios}
        if len(found) == 1:
            times = found.pop()
            sure = len(ratios) > 1 or times is None or not 0.83 < times < 1.2
            return times if sure else None
        return None if ratios else self._split_by_reserves(price_at)

    def _split_by_reserves(self, price_at: Callable[[str], Optional[Bar]]) -> Optional[Fraction]:
        """予約注文の約定しかない記録。約定した値段が、その日の値幅に収まる倍率が1つに決まるときだけ返す。"""
        fills = [(r.fill_price, price_at(r.fill_date)) for r in self.reserves if r.fill_date and r.fill_price > 0]
        fills = [(price, bar) for price, bar in fills if bar is not None]
        fits = lambda times: all(bar.low * 0.999 <= price / times <= bar.high * 1.001 for price, bar in fills)
        if not fills or fits(1):
            return None
        usual = [Fraction(n) for n in range(2, 11)] + [Fraction(3, 2)]
        found = [t for t in usual + [1 / t for t in usual] if fits(t)]
        return found[0] if len(found) == 1 else None

    def split(self, times: Fraction) -> None:
        """株式分割に合わせて、株数を times 倍、値段をその逆にする。代金と損益は変わらない。"""
        count = lambda n: round(n * times)
        for day in self.days:
            day.order, day.price = count(day.order), float(day.price / times)
            day.lots = [[date, count(qty)] for date, qty in day.lots]
        for r in self.reserves:
            r.order, r.price, r.fill_price = count(r.order), float(r.price / times), float(r.fill_price / times)
        self.unit = math.gcd(self.unit, *(abs(x.order) for x in (*self.days, *self.reserves)))  # 端数の株も決済できるように

    def _check_lots(self, order: int, lots: List[list], costs: Costs, credit: bool = False) -> None:
        held = {lot[0]: lot[1] for lot in self.account(costs, self.current).lots
                if lot[1] * order < 0 and (order > 0 or self.fx or bool(lot[4]) == credit)}
        for date, qty in lots:
            if qty % self.unit or qty < 0:
                raise ValueError(f"数量は{self.unit:,}の倍数にしてください。")
            if qty > abs(held.get(date, 0)):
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
        self.reserves = [r for r in self.reserves if r.placed <= self.current]
        for r in self.reserves:
            if r.fill_date > self.current:
                r.fill_date, r.fill_price, r.rate, r.fee, r.rejected, r.seq = "", 0.0, 1.0, 0.0, "", 0
            if r.cancelled > self.current:
                r.cancelled, r.why = "", ""
        self.undone += 1
        return day

    def shortage(self, order: int, mode: str, price: float, rate: float, costs: Costs,
                 a: Optional[Account] = None, credit: bool = False) -> Optional[Shortage]:
        """この価格で約定すると資金が足りないなら、その内訳。足りるか、新しく建てる分がなければ None。

        a は約定する直前の口座で、省略すると練習日の口座。株の信用取引 (credit と、株の新規売り) は、
        建てる代金の委託保証金率の分を、信用の余力から出す。現物の買いは、余力の中の現金で買う。
        """
        a = a or self.account(costs, self.current)
        credit = not self.fx and (credit or (order < 0 and mode == "open"))
        closing = 0 if mode == "open" else min(abs(order), self.closable(a, order, credit))
        if abs(order) == closing:
            return None
        share = 1.0
        if self.fx:
            held = sum(abs(lot[1]) for lot in a.lots) - closing
            free = a.equity(price, rate, True) - held * price * rate
        else:
            free = a.margin(price, rate).free(costs.margin_rate)
            if credit or order < 0:
                share = costs.margin_rate / 100

        def need(qty: int) -> float:
            return (qty - closing) * price * rate * share + (0.0 if self.fx else costs.fee(qty * price))

        if need(abs(order)) <= free:
            return None
        most = closing + max(0, int(free / (price * rate * share)))
        most -= most % self.unit
        while most > closing and need(most) > free:  # 手数料の分
            most -= self.unit
        return Shortage(need(abs(order)), max(0.0, free), max(0, most))

    def _reject_reason(self, day: Day, costs: Costs, a: Optional[Account] = None) -> str:
        if not day.price > 0 or not day.rate > 0:  # 株価データの誤り（0円など）
            return "この足の値段が0以下なので約定できません"
        a = a or self.account(costs, self.current)
        if not self.fx and day.order < 0 and day.mode != "open":
            held = self.closable(a, day.order, day.credit)
            if -day.order <= held:
                return ""
            return "返済する信用買いの株数を超えて売れません" if day.credit else "保有している株数を超えて売れません"
        opening = not self.fx and day.mode == "open" and (day.credit or day.order < 0)
        if opening and costs.margin_min and a.margin(day.price, day.rate).deposit < costs.margin_min:
            return f"信用で建てるには、保証金が{costs.margin_min:,.0f}円以上必要です"
        if self.shortage(day.order, day.mode, day.price, day.rate, costs, a, day.credit) is None:
            return ""
        if self.fx:
            return "資金が足りません（レバレッジは1倍です）"
        if day.credit or day.order < 0:
            return f"資金が足りません（信用の保証金の不足。建てる代金の{costs.margin_rate:g}%が必要です）"
        return "資金が足りません（現金の不足）"

    def finish(self, price: float, rate: float = 1.0) -> None:
        self.ended, self.final_price, self.final_rate = self.current, price, rate

    def profit(self, price: float, rate: float, costs: Costs) -> float:
        a = self.account(costs)
        return a.equity(price, rate, self.fx) - a.deposited

    # --- 保存 ---

    def to_dict(self) -> dict:
        # 長い練習では asdict が遅いので、日ごとの判断は浅いコピーで書く
        out = {f.name: getattr(self, f.name) for f in fields(self)
               if f.name not in ("days", "reserves", "deposits")}
        out["days"] = [{**vars(d), "lots": [list(x) for x in d.lots]} for d in self.days]
        out["deposits"] = [list(x) for x in self.deposits]
        out["reserves"] = [dict(vars(r)) for r in self.reserves]
        used = any(d.credit for d in self.days) or any(r.credit for r in self.reserves)
        for item in out["days"] + out["reserves"]:
            if not item["credit"]:  # 信用取引を使っていなければ、前の版のアプリでも開けるようにする
                item.pop("credit")
        if used:
            return out
        out["version"] = 3
        if not self.reserves:  # 予約注文を使っていなければ、前の版のアプリでも開けるようにする
            out.pop("reserves")
            out["version"] = 2
            if not self.hourly:
                out.pop("interval")
                out["version"] = 1
        return out

    @classmethod
    def from_dict(cls, data: dict) -> "Session":
        """記録を読む。形が違えば ValueError（壊れたファイルでアプリが止まらないように）。"""
        wrong = ValueError("記録ファイルの形式が違います。")
        if not isinstance(data, dict):
            raise wrong
        for key in ("days", "reserves", "deposits"):
            items = data.get(key, [])
            if not isinstance(items, list) or not all(
                    isinstance(x, list if key == "deposits" else dict) for x in items):
                raise wrong
        if not all(len(x) == 2 and isinstance(x[0], str) and _number(x[1]) for x in data.get("deposits", [])):
            raise wrong
        if not all(isinstance(data.get(k), str) for k in ("symbol", "code", "name", "kind", "start", "current")) \
                or not _number(data.get("unit")) or data.get("unit", 0) <= 0:
            raise wrong
        for d in data.get("days", []):
            if not isinstance(d.get("date"), str) or not _number(d.get("order", 0)) \
                    or not _number(d.get("price", 0)) or not isinstance(d.get("lots", []), list):
                raise wrong
        for r in data.get("reserves", []):
            if not isinstance(r.get("placed"), str) or not _number(r.get("order")) or not _number(r.get("price")):
                raise wrong
        basis = data.get("basis", [])
        if isinstance(basis, list) and basis and isinstance(basis[0], str):
            basis = [basis]         # 版5では1日分だけだった
        if not isinstance(basis, list) or not all(
                isinstance(x, list) and len(x) == 2 and isinstance(x[0], str) and _number(x[1]) for x in basis):
            raise wrong
        if not _number(data.get("version", 0)):
            raise wrong
        if data.get("version", 0) > FORMAT_VERSION:
            raise ValueError("新しい版のアプリで作られた記録です。アプリを更新してください。")
        values = {**data, "version": FORMAT_VERSION, "basis": basis}
        values["days"] = [Day(**d) for d in values.get("days", [])]
        values["reserves"] = [Reserve(**r) for r in values.get("reserves", [])]
        if not str(values.get("id", "")).isalnum():  # ファイル名に使うので英数字だけ
            raise ValueError("記録ファイルの形式が違います。")
        return cls(**values)


def split_ratio(old: float, new: float, steps: Sequence[int] = (10,), close: float = 0.003) -> Optional[Fraction]:
    """株価が old から new に直されたときの、株式分割の倍率 (1株が2株なら 2)。分割とは言えなければ None。

    steps は分母の上限で、簡単な比から順に試す。close は許す食い違い。
    """
    if not (old > 0 and new > 0) or not math.isfinite(old / new) or abs(old / new - 1) < 0.01:
        return None
    ratio = old / new
    for most in steps:
        near = Fraction(ratio).limit_denominator(most) if ratio >= 1 \
            else 1 / Fraction(1 / ratio).limit_denominator(most)
        if near != 1 and abs(near / ratio - 1) < close:
            return near
    return None


def _number(value) -> bool:
    return type(value) in (int, float)


def _next_bar(bars: Sequence[Bar], today) -> Optional[Bar]:
    """today より後の最初の足。bars は日付順。"""
    lo, hi = 0, len(bars)
    while lo < hi:
        mid = (lo + hi) // 2
        if bars[mid].date > today:
            hi = mid
        else:
            lo = mid + 1
    return bars[lo] if lo < len(bars) else None


def _apply(a: Account, day: Day, fx: bool, costs: Costs) -> None:
    order, price, rate = day.order, day.price, day.rate
    left = abs(order)
    closed = False
    # 反対売買は、指定された建玉から (残りは古い順に) 決済する
    # 株の売りは、現物の売りなら現物の買いを、返済売りなら信用買いを決済する
    opposite = [] if day.mode == "open" else [
        lot for lot in a.lots if (lot[1] > 0) != (order > 0)
        and (fx or order > 0 or bool(lot[4]) == day.credit)]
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
        if fx or sign < 0 or lot[4]:  # 差金決済は損益だけ。株の現物の買いは売った代金が戻る
            a.cash += gain
        else:
            a.cash += qty * price * rate
        if lot[4] and not fx:  # 信用の金利と貸株料。建てた日から決済した日まで、両端を数える
            days = (dt.date.fromisoformat(day.fill_date[:10]) - dt.date.fromisoformat(lot[0][:10])).days + 1
            charge = costs.carry(sign > 0, qty * lot[2] * lot[3], days)
            a.cash -= charge
            a.interest += charge
        a.realized += gain
        lot[1] -= sign * qty
        left -= qty
        closed = True
    a.lots = [lot for lot in a.lots if lot[1]]
    if left and day.mode != "close":
        qty = left if order > 0 else -left
        same = next((lot for lot in a.lots if lot[0] == day.fill_date and (lot[1] > 0) == (qty > 0)
                     and lot[4] == day.credit), None)
        if same is None:
            a.lots.append([day.fill_date, qty, price, rate, day.credit])
        else:  # 同じ足で同じ向きに建てた分は1つの建玉にまとめる（建玉は建てた日で選ぶので）
            total = same[1] + qty
            cost = same[1] * same[2] + qty * price
            same[3] = (same[1] * same[2] * same[3] + qty * price * rate) / cost if cost else rate
            same[1], same[2] = total, cost / total
        if not fx and order > 0 and not day.credit:
            a.cash -= left * price * rate
    a.cash -= day.fee
    a.fees += day.fee
    if costs.tax and closed:  # 取引の中の利益と損失は通算する
        due = max(0.0, (a.realized - a.fees - a.interest) * costs.tax_rate / 100)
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

    def keep_copy(self, session: Session, why: str) -> Path:
        """中身を大きく変える前の記録を、別の名前で残す。取引の一覧には出ない。"""
        path = self.folder / f"{session.id}-{dt.datetime.now():%Y%m%d-%H%M%S}.{why}"
        path.write_text(json.dumps(session.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        return path

    def load_all(self) -> List[Session]:
        out = []
        for path in sorted(self.folder.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                out.append(Session.from_dict(json.loads(path.read_text(encoding="utf-8"))))
            except (OSError, ValueError, TypeError, KeyError, AttributeError):
                continue
        return out

    def put_aside(self, session: Session, adapt: Callable[[Session], object] = lambda s: None) -> bool:
        """session を記録すると、そこにない操作の記録が消えるときは、別の練習として残す。残したら True。

        adapt は、比べる前に古い記録を今の株価に合わせる処理（株式分割）。
        """
        old = next((s for s in self.load_all() if s.id == session.id), None)
        if old is None:
            return False
        seen = Session.from_dict(old.to_dict())
        adapt(seen)
        seen.basis = session.basis
        ids = {r.id for r in session.reserves}
        if seen == session or (not seen.ended and len(seen.days) < len(session.days)
                               and seen.days == session.days[:len(seen.days)]
                               and all(x in session.deposits for x in seen.deposits)
                               and all(r.id in ids for r in seen.reserves)):
            return False        # 同じか、session のほうが先へ進んでいる
        self.save(replace(old, id=uuid.uuid4().hex))
        return True

    def exists(self, session_id: str) -> bool:
        return (self.folder / f"{session_id}.json").exists()

    def set_current(self, session: Optional[Session]) -> None:
        self.current_file.write_text(session.id if session else "", encoding="utf-8")

    def current(self) -> Optional[Session]:
        try:
            wanted = self.current_file.read_text(encoding="utf-8").strip()
        except (OSError, ValueError):
            return None
        return next((s for s in self.load_all() if s.id == wanted), None)


def lot_name(lot: list, fx: bool = False) -> str:
    """建玉1つの呼び名。株は現物の買い・信用買い・信用売り。"""
    if fx:
        return "買い" if lot[1] > 0 else "売り建て"
    if lot[1] < 0:
        return "信用売り"
    return "信用買い" if lot[4] else "買い"


def holdings_text(a: Account, fx: bool = False) -> str:
    parts = []
    sides = ((1, None, "買い"), (-1, None, "売り建て")) if fx else \
        ((1, False, "買い"), (1, True, "信用買い"), (-1, None, "信用売り"))
    for sign, credit, label in sides:
        qty, avg = a.side(sign, credit)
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
    out, accounts = {}, session.accounts(costs)
    for date, order in orders:
        if date in index:
            a = accounts.at(date)
            mode = pending_mode if date == session.current and pending is not None \
                else modes.get(date, "")
            out[date] = violations(book.rules, series, index[date], order, a.side(1), a.side(-1),
                                   a.cash, rate(parse(date), False), mode)
    return out


def reserve_text(r: Reserve) -> str:
    """予約注文1つの、置いた日・内容・結果。"""
    text = f"{shown(r.placed)} に {r.action} {abs(r.order):,}（{r.price:,.5g}）を予約"
    if r.fill_date and not r.rejected:
        text += f" → {shown(r.fill_date)} に {r.fill_price:,.5g}で約定"
    elif r.fill_date:
        text += f" → {shown(r.fill_date)} に値段に届いたが約定せず（{r.rejected}）"
    elif r.cancelled:
        text += f" → {shown(r.cancelled)} に終了（{r.why}）"
    else:
        text += " → 予約中"
    if r.memo:
        text += f" ／理由: {r.memo}"
    return text


def export_text(session: Session, bars: Sequence[Bar], costs: Costs,
                book: Optional[Rulebook] = None, with_notes: bool = False,
                rate_of: Callable[[dt.date, bool], float] = lambda d, opening: 1.0) -> str:
    """AIに貼り付けて評価してもらうための文章。"""
    end = session.ended or session.current
    upto = [b for b in bars if session.start <= b.date.isoformat() <= end]
    price = session.final_price if session.ended else upto[-1].close
    rate = session.final_rate if session.ended else rate_of(upto[-1].date, False)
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
            text += " ／決済した建玉: " + "、".join(f"{shown(date)}分 {qty:,}" for date, qty, *_ in d.lots)
        if d.memo:
            text += f" ／理由: {d.memo}"
        if d.date in judged:
            broken = judged[d.date]
            text += f" ／{NG}: {words('、'.join(broken), session.hourly)}" if broken else f" ／{OK}"
        lines.append(text)
    if session.reserves:
        lines += ["", "## 予約注文（指値・逆指値。値段に届いた足の中で約定します）"]
        lines += [reserve_text(r) for r in session.reserves]
    lines += ["", "## この期間の値動き（日付,始値,高値,安値,終値,出来高）"]
    lines += [f"{b.date.isoformat()},{b.open:g},{b.high:g},{b.low:g},{b.close:g},{b.volume}" for b in upto]
    lines += [
        "", "## 結果",
        "保有: " + (holdings_text(a, session.fx) + f"（評価価格 {price:,.5g}）" if a.lots else "なし"),
        f"実現損益: {a.realized:+,.0f}円 ／ 含み損益: {a.unrealized(price, rate, session.fx):+,.0f}円",
        f"手数料: {a.fees:,.0f}円 ／ 税金: {a.tax:,.0f}円"
        + (f" ／ 信用の金利・貸株料: {a.interest:,.0f}円" if a.interest else ""),
        f"最終の損益: {session.profit(price, rate, costs):+,.0f}円",
    ]
    if with_notes and book.notes:
        lines += ["", "次のコツ帳の内容を、評価の観点にしてください。", "", notes_text(book.notes).rstrip()]
    return "\n".join(lines) + "\n"
