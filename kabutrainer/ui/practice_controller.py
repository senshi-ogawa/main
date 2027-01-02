"""練習の操作。パネル・リボン・情報バーと、口座の計算 (practice.py) をつなぐ。

練習中は、どの銘柄を開いても練習日より先の株価は読み込まない。
"""
from __future__ import annotations

import datetime as dt
import json
from html import escape
from dataclasses import asdict
from pathlib import Path
from typing import List, Optional

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from .. import analysis as an
from .. import averages as av
from .. import outlook as ol
from .. import jump as jp
from .. import method as md
from .. import method_text as mt
from .. import position as ps
from .. import practice as pr
from .. import rules as rl
from .. import stall
from .. import hourly as hr
from .. import technique as tq
from ..chart_data import ChartData
from ..data.store import Symbol
from ..drawings import ShapeBook
from . import fonts
from .balloon import Balloon
from .costs_dialog import CostsDialog
from .method_dialog import MethodDialog
from .method_text_dialog import MethodTextDialog
from .notes_dialog import NotesDialog
from .practice_panel import PracticePanel
from .rules_dialog import RulesDialog
from .technique_dialog import TechniqueDialog

MEMO_MODES = ("全文", "T", "非表示")
RULE_MODES = ("表示", "アイコンのみ", "非表示")


class PracticeController(QtCore.QObject):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.window = window
        self.store = window.store
        data = window.db.parent
        self.files = pr.SessionFiles(data / "practices")
        self.costs_file = data / "costs.json"
        self.costs = pr.load_costs(self.costs_file)
        self.book_file = data / "rulebook.json"
        self.book = rl.load_rulebook(self.book_file)
        self.balloon = Balloon()
        self.method_days: dict = {}  # 日ごとの、手法の型と違うところ
        self.rule_mode = "表示"
        self.session: Optional[pr.Session] = self.files.current()
        if self.session is not None and self.trouble(self.session):
            self.session = None     # 株価がなくなった練習では開けない。記録は「取引の一覧」に残る
        self.save_failed = False
        self.order_side = 0  # +1 買い / -1 売り
        self.memo_mode = "全文"
        self.order_lots: Optional[list] = None  # 決済する建玉の指定。None は古い順
        self.order_mode = ""  # open 新規 / close 決済 / 空はキー操作
        self.order_credit = False  # 株の信用取引（信用買い・信用売り・返済売り）
        self.next_amount: Optional[int] = None  # 次に始める練習の資金
        p = self.panel = PracticePanel()
        self.library = tq.Library(window.db.parent / "techniques.json")
        self.show_advice = window.settings.value("show_advice") != "false"
        p.show_advice(self.show_advice)
        p.method.activated.connect(lambda _: self.choose_method(p.method.currentData()))
        p.edit_method.clicked.connect(self.edit_methods)
        p.advice.clicked.connect(self.toggle_advice)
        p.advice2.clicked.connect(self.toggle_advice)
        p.techniques.clicked.connect(self.edit_techniques)
        p.advice3.clicked.connect(self.toggle_advice)
        self.outlook_data: tuple = (None, 1)  # 今後の見通しに使う株価（練習日まで）と、小数の桁
        wanted = str(window.settings.value("outlook_days", 20))
        saved_days = next((i for i in range(p.outlook_days.count()) if str(p.outlook_days.itemData(i)) == wanted), -1)
        p.outlook_days.setCurrentIndex(saved_days if saved_days >= 0 else p.outlook_days.findData(20))
        p.outlook_days.activated.connect(self._outlook_days_chosen)
        p.tabs.currentChanged.connect(lambda _: self.show_outlook())
        p.outlook.linkActivated.connect(lambda _: self.toggle_outlook_more())
        self.outlook_width = ol.BACK    # 形や流れを見る本数。最新の足を含む範囲を「分析」すると、その本数になる
        self.outlook_more = False       # 見込みの低い進み方も出すか
        saved = str(window.settings.value("advice_levels", "1,2,3"))
        self.levels = {int(x) for x in saved.split(",") if x.strip() in ("1", "2", "3")} \
            if saved != "none" else set()
        for level, box in p.levels.items():
            box.setChecked(level in self.levels)
            box.toggled.connect(lambda on, n=level: self.set_level_shown(n, on))
        p.buy.clicked.connect(lambda: self.add_order(1))
        p.sell.clicked.connect(lambda: self.window.open_action("sell"))
        p.nothing.clicked.connect(self.clear_order)
        p.quantity.valueChanged.connect(lambda _: self._quantity_changed())
        p.next.clicked.connect(self.next_day)
        p.end.clicked.connect(self.ask_end)
        p.memo.returnPressed.connect(self.window.chart.setFocus)
        for keys, action in (("B", lambda: self.add_order(1)), ("S", lambda: self.add_order(-1)),
                             ("Esc", self._escape), ("M", self.open_memo), ("A", self.toggle_advice),
                             ("Right", self.next_day), ("J", self.ask_run),
                             ("R", lambda: self.active and self.window.open_action("reserve"))):
            shortcut = QtGui.QShortcut(QtGui.QKeySequence(keys), window)
            shortcut.activated.connect(action)

    def _escape(self) -> None:
        if not self.window.chart.release():  # チャートに解除するものがなければ、注文を取り消す
            self.clear_order()

    # --- 練習日 ---

    @property
    def active(self) -> bool:
        return self.session is not None and not self.session.ended

    def quotes(self) -> dict:
        s = self.session
        return hr.quotes(self.store, self.cutoff(), s.symbol if s else "", bool(s and s.fx))

    def cutoff(self) -> Optional[dt.date]:
        """これより先の株価を見せない日 (1時間足の練習では、終わった足の時刻)。終了した取引を開いている間も同じ。"""
        return self.session.current_date if self.session else None

    def symbol(self) -> Optional[Symbol]:
        if self.session is None:
            return None
        return next((s for s in self.store.symbols(active_only=False)
                     if s.symbol == self.session.symbol), None)

    def bars(self, session: pr.Session, upto: bool = True) -> list:
        """練習で使う足。upto なら練習日まで。"""
        end = session.current_date if upto else None
        return self.store.hours(session.symbol, end=end) if session.hourly else self.store.bars(session.symbol, end=end)

    def trouble(self, session: pr.Session) -> str:
        """この取引を開けない理由。開けるなら空。"""
        try:
            bars = self.bars(session)
        except (KeyError, ValueError, TypeError, AttributeError):    # 銘柄がないか、記録の日付がおかしい
            bars = []
        if not bars or all(s.symbol != session.symbol for s in self.store.symbols(active_only=False)):
            return (f"{session.code} {session.name} の{'1時間足' if session.hourly else '株価'}データがありません。"
                    "「株価データの更新」で" + ("「1時間足も取得する」に印を付けて" if session.hourly else "")
                    + "取得してから開いてください。")
        try:
            self.rate(bars[-1].date, symbol=session.symbol)
        except ValueError as e:
            return str(e)
        return ""

    @property
    def hourly(self) -> bool:
        return self.session is not None and self.session.hourly

    def words(self, text: str) -> str:
        return hr.words(text, self.hourly)

    def rate_for(self, session):
        return lambda date, opening=False: self.rate(date, opening, session.symbol)

    def rate(self, date: dt.date, opening: bool = False, symbol: str = "") -> float:
        """価格の通貨から円への換算。円建て以外の為替ペアは、ドル円を使う。"""
        symbol = symbol or self.session.symbol
        if not symbol.endswith("=X") or symbol.endswith("JPY=X"):
            return 1.0
        before = date - dt.timedelta(days=5 if hr.is_hourly(date) else 14)
        try:
            if hr.is_hourly(date):
                hours = self.store.hours("USDJPY=X", start=before, end=date)
                if hours:
                    return hours[-1].open if opening and hours[-1].date == date else hours[-1].close
                last = hr.day_of(date, True) - dt.timedelta(days=1)  # 今日の日足には、先の値が入っている
                bars, opening = self.store.bars("USDJPY=X", start=before.date(), end=last), False
            else:
                bars = self.store.bars("USDJPY=X", start=before, end=date)
        except KeyError:
            bars = []
        if not bars:
            raise ValueError("円に換算するためのドル円のデータがありません。")
        return bars[-1].open if opening else bars[-1].close

    def _bars_near(self, s: pr.Session, start: dt.date, end: dt.date) -> list:
        try:
            return self.store.hours(s.symbol, start, end) if s.hourly else self.store.bars(s.symbol, start, end)
        except KeyError:
            return []

    def split_times(self, s: pr.Session):
        """記録した後の株式分割の倍率。なければ None。"""
        def bar(date: str):
            found = self._bars_near(s, hr.parse(date), hr.parse(date))
            return found[0] if found else None

        return s.split_since(bar)

    def adapt(self, s: pr.Session) -> None:
        """株式分割で直された株価に、記録の株数と値段を合わせる。次に気づくための目印も付け直す。"""
        times = self.split_times(s)
        if times is not None:
            s.split(times)
        if times is not None or len(s.basis) < 3:
            now = s.current_date
            s.basis = [[b.date.isoformat(), b.close]
                       for b in self._bars_near(s, now - dt.timedelta(days=30), now)[-pr.BASIS:]]

    def match_split(self) -> str:
        """記録した後に株式分割で株価が直されていたら、練習の株数と値段も合わせる。利用者への知らせを返す。"""
        s = self.session
        if not self.active or s.fx:
            return ""
        times, before = self.split_times(s), s.basis
        if times is not None:
            try:
                self.files.keep_copy(s, "before-split")
            except OSError:
                return ""       # 元の記録を残せないうちは、変えない
            self.clear_order()
        self.adapt(s)
        if times is not None or s.basis != before:
            self.save(s)
        if times is None:
            return ""
        return (f"{s.code} {s.name} は、株式分割（または併合）で過去の株価が直されました。\n"
                f"練習の株数を{float(times):g}倍に、買値や予約注文の値段を{float(1 / times):.4g}倍に合わせました。損益は変わりません。\n"
                "チャートに描いた線は、前の値段のままです。必要なら描き直してください。")

    def _check_split(self) -> None:
        """株価の更新の途中でも、進む前に株式分割を見る。合わせたときは、進まずに ValueError で知らせる。"""
        text = self.match_split()
        if text:
            self.window.reload(keep_width=True)
            raise ValueError(text)

    def save(self, session: pr.Session) -> None:
        """練習を記録する。書き込めないときは知らせて、練習は続けられるようにする。"""
        try:
            self.files.save(session)
        except OSError as e:
            if not self.save_failed:     # 1日進めるたびに窓を出さない
                self.save_failed = True
                self.warn(f"練習の記録を保存できませんでした。このまま閉じると、ここから先の練習は残りません。\n"
                          f"ディスクの空きと、次のフォルダに書き込めるかを確かめてください。\n{self.files.folder}\n{e}")
            return
        self.save_failed = False

    # --- 操作 ---

    def start(self, date: dt.date, amount: float, keep_width: bool = False) -> None:
        symbol = self.window.current
        if symbol is None:
            raise ValueError("銘柄を選んでください。")
        interval = self.window.interval
        if interval == hr.HOUR:
            bars = self.store.hours(symbol.symbol)
            if not hr.is_hourly(date):
                date = hr.start_of_day(date, symbol.kind == "fx")
            if not bars:
                raise ValueError("この銘柄の1時間足がまだありません。取得が終わってから、もう一度試してください。")
            if date < bars[0].date - dt.timedelta(days=7):
                raise ValueError(f"1時間足は {hr.full(bars[0].date)} からです。それより後の日を選んでください。")
        else:
            bars = self.store.bars(symbol.symbol)
        first = next((b for b in bars if b.date >= date), None)
        if first is None or first.date == bars[-1].date:
            raise ValueError("そこから先の株価データがありません。もっと前を選んでください。")
        self.rate(first.date, symbol=symbol.symbol)
        day = first.date.isoformat()
        session = pr.Session(symbol.symbol, symbol.code, symbol.name, symbol.kind, symbol.unit,
                             start=day, current=day, method=self.book.method, interval=interval,
                             basis=[[b.date.isoformat(), b.close] for b in bars if b.date <= first.date][-pr.BASIS:])
        session.deposit(amount)
        self.save(session)
        self._open(session, keep_width)

    def _open(self, session: Optional[pr.Session], keep_width: bool = False) -> None:
        trouble = self.trouble(session) if session is not None else ""
        if trouble:
            self.warn(trouble)
            return
        documents = getattr(self.window, "documents", None)     # 起動の途中ではまだない
        if documents and self.session and (session is None or session.id != self.session.id):
            documents.detach()
        self.session = session
        try:
            self.files.set_current(session)
        except OSError:
            pass        # 書き込めないことは、記録を保存するときに知らせる
        if session is not None:
            self.window.use_interval(session.interval)
        self.order_side, self.order_lots, self.order_mode = 0, None, ""
        self.panel.quantity.setValue(0)
        self.panel.memo.clear()
        symbol = self.symbol()
        if symbol is not None:
            self.window.current = symbol
        self.window.reload(keep_width=keep_width)
        self.window.chart.setFocus()

    def add_order(self, side: int) -> None:
        """b / s。押すたびに1単元ずつ増える。反対側を押すと入れ直し。"""
        if not self.active:
            return
        self.order_lots = None
        if side != self.order_side or self.order_mode or self.order_credit:
            self.order_mode, self.order_credit = "", False
            self.panel.quantity.setValue(0)
            self.order_side = side
        self.panel.quantity.setValue(self.panel.quantity.value() + self.session.unit)
        self._show_order()

    def set_order(self, side: int, qty: int, mode: str, lots: Optional[list] = None,
                  credit: bool = False) -> None:
        """操作の箱からの注文。次の日へ進むと約定する。credit は株の信用取引。"""
        if not self.active:
            return
        self.session.check_order(qty)
        self.order_side, self.order_mode, self.order_lots = side, mode, None
        self.order_credit = bool(credit and not self.session.fx)
        self.panel.quantity.setValue(qty)
        self.order_lots = lots
        self._show_order()

    def holdings(self, sign: int, credit: Optional[bool] = None) -> list:
        """買い (+1) か売り建て (-1) の建玉 [建てた日, 数量, 価格, 換算]。数量は正の数。

        credit を指定すると、株の現物 (False) か信用 (True) の建玉だけ。株の売り建ては、いつも信用。
        """
        if self.session is None:
            return []
        return [[lot[0], abs(lot[1]), lot[2], lot[3]] for lot in self.session.account(self.costs).lots
                if lot[1] * sign > 0 and (credit is None or self.session.fx or lot[1] < 0
                                          or bool(lot[4]) == credit)]

    def close_lot(self, sign: int, date: str, qty: int, credit: bool = False) -> None:
        """sign 側の建玉を1つ選んで決済する。ほかの建玉を選ぶと、注文に足される。"""
        side = -sign
        credit = credit and sign > 0
        picks = dict(self.order_lots or []) if self.order_side == side and self.order_mode == "close" \
            and self.order_credit == credit else {}
        picks[date] = qty
        self.set_order(side, sum(picks.values()), "close", [list(x) for x in picks.items()], credit)

    def close_all(self, sign: int, credit: bool = False) -> None:
        credit = credit and sign > 0
        lots = self.holdings(sign, credit if sign > 0 else None)
        if lots:
            self.set_order(-sign, sum(l[1] for l in lots), "close", [[l[0], l[1]] for l in lots], credit)

    def lot_gain(self, sign: int, qty: int, cost: float, cost_rate: float, now: tuple) -> float:
        """建玉1つの損益 (円)。now は latest_price の値。"""
        price, rate = now
        return sign * qty * ((price - cost) * rate if self.session.fx else price * rate - cost * cost_rate)

    def latest_price(self) -> tuple:
        """練習日 (1時間足なら、今の足) の終値と、円への換算。"""
        last = self.bars(self.session)[-1]
        return last.close, self.rate(last.date)

    def _quantity_changed(self) -> None:
        if self.order_lots and sum(q for _d, q in self.order_lots) != self.panel.quantity.value():
            self.order_lots = None  # 数量を手で変えたら、古い順に戻す
        self._show_order()

    def clear_order(self) -> None:
        self.order_side, self.order_lots, self.order_mode, self.order_credit = 0, None, "", False
        self.panel.quantity.setValue(0)
        self._show_order()

    def open_memo(self) -> None:
        if self.active:
            self.window.show_practice_dock()
            self.panel.memo.setFocus()

    # --- 資金不足の知らせ ---

    def _funds_text(self, side: int, lack: pr.Shortage, basis: str, credit: bool = False) -> str:
        s = self.session
        unit = "通貨" if s.fx else "株"
        verb = "買える" if side > 0 else "売れる"
        lines = [f"必要なお金：<b>約{lack.need:,.0f}円</b>（{basis}）", f"使えるお金：<b>{lack.free:,.0f}円</b>"]
        if lack.most:
            lines.append(f"今の資金で{verb}のは、<b>最大 {lack.most:,}{unit}</b>です。")
        else:
            lines.append(f"一番少ない {s.unit:,}{unit} にも足りません。")
        if not s.fx and (side < 0 or credit):
            lines.append(f"信用取引は、建てる代金の{self.costs.margin_rate:g}%の保証金で建てられます。"
                         "現物株は保証金に数えず、信用の建玉の含み損は保証金から引きます。")
        lines.append("資金は、チャートの右クリックの「架空資金の入金」で足せます。")
        return "<br>".join(lines)

    def check_funds(self, side: int, qty: int, mode: str, credit: bool = False) -> str:
        """練習日の終値で計算して、資金が足りなければ知らせる文。足りれば空。"""
        price, rate = self.latest_price()
        s = self.session
        if not s.fx and mode == "open" and (credit or side < 0) and self.costs.margin_min:
            deposit = s.account(self.costs, s.current).margin(price, rate).deposit
            if deposit < self.costs.margin_min:
                return (f"信用で建てるには、保証金（現金から信用の含み損を引いた額）が"
                        f"<b>{self.costs.margin_min:,.0f}円以上</b>必要です。<br>"
                        f"今の保証金：<b>{max(0.0, deposit):,.0f}円</b><br>"
                        "資金は、チャートの右クリックの「架空資金の入金」で足せます。")
        lack = s.shortage(side * qty, mode, price, rate, self.costs, credit=credit)
        return self._funds_text(side, lack, self.words("今日の終値で計算"), credit) if lack else ""

    def _order_warning(self) -> tuple:
        """入力中の注文の (見出し, 説明)。問題がなければ空。"""
        qty, side = self.panel.quantity.value(), self.order_side
        if not (self.active and qty and side):
            return ()
        if side < 0 and self.order_mode != "open" and not self.session.fx:
            credit = self.order_credit
            held = sum(lot[1] for lot in self.holdings(1, credit))
            if qty > held:
                name = "信用買い" if credit else "現物の保有"
                return (f"{name}の株数を超えています",
                        f"{name}は {held:,}株です。持っていない株を売るときは、<br>"
                        "操作の箱の「売る」から「信用で新規に売る」を選んでください。")
            return ()
        text = self.check_funds(side, qty, self.order_mode, self.order_credit)
        return ("資金が足りません", text) if text else ()

    def _warn_near_order(self, title: str, text: str, seconds: int = 0) -> None:
        """注文を入れている場所のそばに、吹き出しを出す。"""
        box, quantity = self.window.action_box, self.panel.quantity
        if box.isVisible() and not quantity.hasFocus():
            self.balloon.point(box.order, box, title, text, seconds)
        elif quantity.isVisible():
            self.balloon.point(quantity, quantity, title, text, seconds)
        else:
            self.warn(f"{title}\n{text.replace('<br>', chr(10)).replace('<b>', '').replace('</b>', '')}")

    def _show_order(self) -> None:
        qty = self.panel.quantity.value()
        if not qty:
            text = "何もしない"
        elif not self.order_side:
            text = "「買い」か「売り」を選んでください"
        else:
            text = f"{pr.order_name(self.order_side, self.order_mode, self.order_credit)} {qty:,}"
        ordered = bool(qty and self.order_side and self.active)
        if ordered:
            text += "通貨" if self.session.fx else "株"
        if qty and self.order_lots:
            text += "（" + "、".join(f"{hr.short(d)}分 {q:,}" for d, q in self.order_lots) + "）"
        when = self._fill_time() if ordered else ""
        self.panel.order_label.setText(f"{when}\n{text}" if when else f"→ {text}")
        self.window.action_box.order.setText(f"{when}\n{text}" if when else self.words(f"次の日：{text}"))
        self.window.action_box.fit()
        self._show_rule_check()
        self._show_position()
        warning = self._order_warning()
        if warning:
            self._warn_near_order(*warning)
        else:
            self.balloon.dismiss()

    # --- 建玉と助言 ---

    def _view(self) -> ps.View:
        s = self.session
        price, rate = (s.final_price, s.final_rate) if s.ended else self.latest_price()
        return ps.read(s, price, rate, self.costs)

    def break_even(self, symbol: Symbol) -> Optional[float]:
        """チャートに線で出す、全体の損益がゼロになる株価。"""
        return self._view().break_even if self.active and symbol.symbol == self.session.symbol else None

    def _show_position(self) -> None:
        s = self.session
        if s is None:
            return
        view, after, note, method = self._view(), None, "", ""
        if s.ended:
            view.advice = ["この練習は終わっています。"]
        else:
            order = self.order_side * self.panel.quantity.value()
            if order and not self._order_warning():
                after = ps.preview(s, order, self.order_mode, self.order_lots, *self.latest_price(), self.costs,
                                   self.order_credit)
            bars = self.bars(s)
            lines = [x for x in self.averages() if x.key]
            close = np.array([b.close for b in bars[-max(x.reach for x in lines):]])
            facts = [f"{x.label}より{'上' if close[-1] > line else '下' if close[-1] < line else '同じ'}"
                     for x in lines for line in [x.values(close)[-1]] if np.isfinite(line)]
            if facts and self.show_advice:
                note = f"参考：今日の終値は、{'、'.join(facts)}です。"
            now = stall.describe(stall.current(ChartData.from_bars(bars)), 3 if s.fx else 1)
            if now:
                view.advice.insert(0, now)
            chosen = self.book.find_method(s.method)
            if chosen:
                result = md.review(s, bars, self.costs, chosen, order, self.order_mode, self.rate, history=False)
                method = md.to_html(chosen, result, order, "通貨" if s.fx else "株", self.show_advice)
        if self.method_days and self.show_advice:
            kept = sum(not broken for broken in self.method_days.values())
            note += f"{'<br>' if note else ''}型どおりだった日：{len(self.method_days)}{'本' if s.hourly else '日'}のうち{kept}{'本' if s.hourly else '日'}"
        self.panel.position.setText(fonts.sized(self.words(ps.to_html(s, view, after, note, method, self.show_advice))))

    def toggle_advice(self) -> None:
        self.set_show_advice(not self.show_advice)

    def set_show_advice(self, on: bool) -> None:
        """助言を出すか。建玉の数字と、やめる条件の知らせは、いつも出す。"""
        self.show_advice = on
        self.window.settings.setValue("show_advice", "true" if on else "false")
        self.panel.show_advice(on)
        self._show_position()
        self.show_forecast()

    # --- 節目と予想 ---

    def forecast(self, data: Optional[ChartData], decimals: int) -> tuple:
        """選んだ手法の結果を練習パネルに出し、チャートに描く線とレンジを返す。data は練習日までの株価。"""
        if data is not self.outlook_data[0]:
            self.outlook_width = ol.BACK
        self.outlook_data = (data, decimals)
        self.show_outlook()
        label = self.panel.forecast
        if data is None or not len(data):
            label.setText("チャートに銘柄を出すと、節目の価格と予想レンジがここに出ます。")
        elif not self.show_advice:
            label.setText("助言を隠しています。「助言を出す」か A キーで戻ります。")
        elif not self.library.active():
            label.setText("表示する手法が選ばれていません。「手法を選ぶ・読み込む」から選べます。")
        else:
            result = tq.run(self.library.active(), data, decimals)
            levels = sorted(self.levels)
            label.setText(hr.words(tq.to_html(result, data, decimals, levels), data.hourly))
            return (tq.gathered(result.lines, tq.near_width(data), levels),
                    [(r.low, r.high, r.days) for r in result.ranges])
        return [], []

    def set_level_shown(self, level: int, on: bool) -> None:
        """節目の重要度ごとに、出すか隠すか。覚えておき、次に開いたときも同じにする。"""
        (self.levels.add if on else self.levels.discard)(level)
        self.window.settings.setValue("advice_levels", ",".join(map(str, sorted(self.levels))) or "none")
        box = self.panel.levels[level]
        if box.isChecked() != on:
            box.setChecked(on)
        self.show_forecast()

    def show_forecast(self) -> None:
        chart = self.window.chart
        chart.set_advice(*self.forecast(chart.data, chart.decimals))
        chart.set_advice_zigzag(self.wants_zigzag())

    def wants_zigzag(self) -> bool:
        """ジグザグの手法を選んでいれば、チャートにジグザグを描く。"""
        return self.show_advice and any(t.id == "zigzag" or "ジグザグ" in t.name for t in self.library.active())

    # --- 今後の見通し ---

    def _outlook_days_chosen(self, _index: int) -> None:
        self.window.settings.setValue("outlook_days", self.panel.outlook_days.currentData())
        self.show_outlook()

    def toggle_outlook_more(self) -> None:
        self.outlook_more = not self.outlook_more
        self.show_outlook()

    def analyze_latest(self, first: int) -> an.Result:
        """first 本目から最新の足までを「分析」する。見通しも同じ範囲で立て直し、両方を同じ内容にする。"""
        data = self.outlook_data[0]
        self.outlook_width = ol.span(first, len(data) - 1)
        return ol.examine(data, len(data) - 1, self.outlook_width, self.averages(), self.own_techniques())

    def own_techniques(self) -> list:
        """見通しの根拠に加える、読み込んだ手法。「手法を選ぶ・読み込む」で選んでいるものだけ。"""
        return [t for t in self.library.active() if t.own]

    def averages(self) -> av.Lines:
        """分析と見通しに使う移動平均線。チャートに出ている線に合わせる。"""
        return av.pick(self.window.chart.indicators)

    def outlook_html(self) -> str:
        """見通しの文章。タブと「分析」の両方がこれを使う。"""
        data, decimals = self.outlook_data
        days = self.panel.outlook_days.currentData()
        # 手法の成績は株で集計したものなので、為替には出さない
        symbol = self.window.current
        stats = self.window.stats if symbol is not None and symbol.kind == "stock" else None
        lines, own = self.averages(), self.own_techniques()
        found = ol.evidence(data, stats, days, self.outlook_width, lines, own) if self.outlook_more else []
        return hr.words(ol.to_html(ol.read(data, days, self.outlook_width, lines, own), found, data, decimals, days,
                                   self.outlook_more, av.describe(lines, self.window.chart.indicators)), data.hourly)

    def show_outlook(self) -> None:
        """今後の見通し。計算が少し重いので、タブか「分析」で見ているときだけ計算する。"""
        panel, dialog = self.panel, self.window.analysis
        data = self.outlook_data[0]
        tab = panel.tabs.currentWidget() is panel.outlook_page
        text = ""
        if data is None or not len(data):
            text = "チャートに銘柄を出すと、今後の見通しがここに出ます。"
        elif (tab and self.show_advice) or (dialog is not None and dialog.forecast is not None):
            text = self.outlook_html()
            if dialog is not None:
                dialog.set_forecast(text)
        if tab:
            panel.outlook.setText(text if self.show_advice or data is None or not len(data)
                                  else "助言を隠しています。「助言を出す」か A キーで戻ります。")

    def edit_techniques(self) -> None:
        chart = self.window.chart
        dialog = TechniqueDialog(self.library, lambda t: tq.check(t, chart.data, chart.decimals), self.window)
        dialog.changed.connect(self.show_forecast)   # 見通しも、読み込んだ手法で立て直す
        dialog.exec()

    def _show_methods(self) -> None:
        """選べる型の一覧。練習中はその練習の型、練習していなければ次に使う型を選んでおく。"""
        box = self.panel.method
        box.clear()
        box.addItem("使わない", "")
        for m in self.book.methods:
            box.addItem(m.name, m.id)
        box.setCurrentIndex(max(0, box.findData(self.session.method if self.session else self.book.method)))

    def choose_method(self, key: str) -> None:
        self.book.method = key
        if self.session is not None:
            self.session.method = key
            self.save(self.session)
        self.save_book()

    def edit_methods(self) -> None:
        dialog = MethodDialog(self.book.methods, self.panel.method.currentData() or "", self.window)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self.book.methods = dialog.methods
            self.save_book()

    def method_text(self, method: rl.Method, request: bool) -> str:
        return mt.write(method, self.book, self.files.load_all(), lambda s: self.bars(s, False), self.costs, self.rate_for, request)

    def show_method_text(self) -> None:
        if not self.book.methods:
            self.warn("先に「手法の型」で型を作ってください。")
            return
        MethodTextDialog(self.book.methods, self.panel.method.currentData() or "", self.method_text, self.window).exec()

    def _fill_time(self) -> str:
        """注文が約定する時。日付だけを見せ、先の株価は見せない。"""
        today = self.session.current_date
        load = self.store.hours if self.hourly else self.store.bars
        day = next((b.date for b in load(self.session.symbol, start=today) if b.date > today), None)
        if day is None:
            return self.words("次の日の始値で")
        return f"次の{'足' if self.hourly else '日'}（{day.month}/{day.day} {hr.weekday(day)}" \
               + (f" {day.hour}時" if self.hourly else "") + "）の始値で"

    def _judge(self, pending: Optional[int] = None, mode: str = "") -> dict:
        s = self.session
        bars = self.bars(s)
        return pr.judge(s, bars, self.costs, self.book, pending, self.rate, mode)

    def _show_rule_check(self) -> None:
        """入力中の注文がルールに沿っているか。売買は止めない。"""
        label = self.panel.rule_label
        qty = self.panel.quantity.value()
        broken = None
        if self.active and self.rule_mode != "非表示" and (not qty or self.order_side):
            judged = self._judge(self.order_side * qty, self.order_mode)
            broken = judged.get(self.session.current)
        # 何もしていない日は、守れていない「売る」ルールがあるときだけ知らせる
        if broken is None or (not qty and not broken):
            label.clear()
            label.setToolTip("")
            return
        full = self.words(f"{rl.NG}：{'／'.join(broken)}") if broken else rl.OK
        short = "✕" if broken else "○"
        label.setText(full if self.rule_mode == "表示" else short)
        label.setToolTip(full)
        label.setStyleSheet(f"color: {'#c0392b' if broken else '#2c7a4b'}")

    def advance(self, bars: Optional[list] = None, save: bool = True) -> pr.Day:
        """今の入力で次の日 (1時間足なら次の足) へ進む。誤りは ValueError。bars は読み込み済みの全部の足。"""
        if not self.active:
            raise ValueError("練習を始めてください。")
        qty = self.panel.quantity.value()
        if qty and not self.order_side:
            raise ValueError("「買い」か「売り」を選んでください。")
        if bars is None:
            bars = self.bars(self.session, False)
        day = self.session.advance(bars, self.order_side * qty, self.panel.memo.text(),
                                   self.costs, self.rate, self.order_lots, self.order_mode, self.order_credit)
        if save:  # 日付ジャンプでは、最後に1回だけ保存する
            self.save(self.session)
        self.order_side, self.order_lots, self.order_mode, self.order_credit = 0, None, "", False
        self.panel.quantity.setValue(0)
        self.panel.memo.clear()
        return day

    def next_day(self) -> None:
        if not self.active:
            return
        try:
            self._check_split()
            day = self.advance()
        except ValueError as e:
            self.warn(str(e))
            return
        rejected = self._rejected_note(day)
        symbol = self.symbol()
        same = self.window.current and self.window.current.symbol == self.session.symbol
        self.window.current = symbol
        self.window.reload(keep_width=bool(same))
        self.window.chart.setFocus()
        done = self._settled_text(self.session.current)
        if done:
            self.window.status.setText("予約注文: " + "／".join(done))
        if day.rejected:
            self.window.status.setText(f"注文は約定しませんでした: {day.rejected}")
        self._tell(rejected + self._reserve_note() + self._margin_note())

    def _tell(self, notes: List[tuple]) -> None:
        """(題, 文章) の知らせを、1つの吹き出しにまとめて出す。"""
        if len(notes) == 1:
            self._warn_near_order(*notes[0], 15)
        elif notes:
            self._warn_near_order("、".join(title.split("（")[0] for title, _text in notes),
                                  "<br><br>".join(f"<b>{title}</b><br>{text}" for title, text in notes), 20)

    def _rejected_note(self, day: pr.Day) -> List[tuple]:
        """約定しなかった注文の知らせ。その足へ進んだ直後に作る。"""
        if not day.rejected:
            return []
        lack = self.session.shortage(day.order, day.mode, day.price, day.rate, self.costs, credit=day.credit)
        if lack:
            return [("資金が足りず、約定しませんでした",
                     self._funds_text(1 if day.order > 0 else -1, lack, "始値で計算", day.credit))]
        return [("約定しませんでした", day.rejected)]

    def margin_text(self) -> str:
        """信用の建玉があるときの、保証金と維持率の1行。なければ空。"""
        s = self.session
        if s is None or s.fx:
            return ""
        price, rate = (s.final_price, s.final_rate) if s.ended else self.latest_price()
        m = s.account(self.costs).margin(price, rate)
        if m.ratio is None:
            return ""
        text = (f"信用：建玉 {m.value:,.0f}円、保証金 {m.deposit:,.0f}円、維持率 {m.ratio:.1f}%、"
                f"余力 {max(0.0, m.free(self.costs.margin_rate)):,.0f}円")
        if m.ratio < self.costs.margin_keep:
            text += f"（維持率が{self.costs.margin_keep:g}%を下回っています：追証）"
        return text

    def _margin_note(self) -> List[tuple]:
        """信用の維持率が最低を下回ったときの知らせ。練習なので、建玉を勝手に決済はしない。"""
        s = self.session
        if s is None or s.fx:
            return []
        m = s.account(self.costs).margin(*self.latest_price())
        if m.ratio is None or m.ratio >= self.costs.margin_keep:
            return []
        need = m.value * self.costs.margin_rate / 100 - m.deposit
        return [("追証です（保証金維持率が足りません）",
                 f"維持率は <b>{m.ratio:.1f}%</b> で、最低の {self.costs.margin_keep:g}% を下回りました。<br>"
                 f"本当の取引なら、入金（約{need:,.0f}円で委託保証金率の{self.costs.margin_rate:g}%に戻ります）か、"
                 "建玉の決済が求められます。<br>練習では、建玉はそのまま残します。")]

    # --- 予約注文と、条件で進める ---

    def reserve_label(self, r: pr.Reserve) -> str:
        unit = "通貨" if self.session.fx else "株"
        return f"{r.action} {abs(r.order):,}{unit}（{ps.price_text(self.session, r.price)}）"

    def place_reserve(self, side: int, kind: str, price: float, qty: int, mode: str,
                      credit: bool = False) -> None:
        """操作の箱からの予約注文。次の足から、値段に届けば約定する。誤りは ValueError。"""
        if not self.active:
            raise ValueError("練習を始めてください。")
        self._check_split()
        r = self.session.place(side * qty, kind, price, mode, self.costs, self.panel.memo.text(), credit)
        self.save(self.session)
        self.window.status.setText(f"予約しました: {self.reserve_label(r)}")
        self.show_reserves()

    def cancel_reserve(self, reserve_id: str) -> None:
        if not self.active:
            return
        try:
            self.session.cancel(reserve_id)
        except ValueError as e:
            self.warn(str(e))
            return
        self.save(self.session)
        self.refresh()                       # 売買の履歴にもすぐ出す
        self.window.status.setText("予約注文を取り消しました。")

    def waiting(self) -> List[pr.Reserve]:
        return self.session.waiting() if self.active else []

    def show_reserves(self) -> None:
        """予約中の注文を、チャートの線と、操作の箱の一番下に出す。"""
        items = []
        if self.active and self.window.current is not None and self.window.current.symbol == self.session.symbol:
            items = [(r.price, self.reserve_label(r), 1 if r.order > 0 else -1) for r in self.waiting()]
        self.window.chart.set_reserves(items)
        self.window.action_box.show_holdings()

    def _settled_text(self, date: str) -> List[str]:
        out = []
        for r in self.session.settled_on(date):
            if r.fill_date and not r.rejected:
                out.append(f"{self.reserve_label(r)}が {ps.price_text(self.session, r.fill_price)} で約定")
            elif r.fill_date:
                out.append(f"{self.reserve_label(r)}は約定せず（{r.rejected}）")
            else:
                out.append(f"{self.reserve_label(r)}は終了（{r.why}）")
        return out

    def _reserve_note(self) -> List[tuple]:
        """今の足で約定しなかった予約注文の知らせ。"""
        failed = [r for r in self.session.settled_on(self.session.current) if r.rejected]
        return [("予約注文が約定しませんでした",
                 "<br>".join(f"{self.reserve_label(r)}：{r.rejected}" for r in failed))] if failed else []

    def conditions(self) -> jp.Conditions:
        try:
            saved = json.loads(self.window.settings.value("jump_conditions") or "{}")
        except (TypeError, ValueError):
            saved = {}
        return jp.Conditions.from_dict(saved if isinstance(saved, dict) else {})

    def set_conditions(self, conditions: jp.Conditions) -> None:
        self.window.settings.setValue("jump_conditions", json.dumps(conditions.to_dict()))

    def run_until(self, conditions: jp.Conditions) -> tuple:
        """条件のどれかが起きるまで進む。入力中の注文は最初の足で出す。(進んだ本数, 止まった理由)。"""
        if not self.active:
            raise ValueError("練習を始めてください。")
        self._check_split()
        s = self.session
        bars = self.bars(s, False)
        chart = self.window.chart
        shapes = chart.shapes if self.window.current is not None and self.window.current.symbol == s.symbol \
            else self.window.shape_book.get(s.symbol)
        shapes = [x for x in shapes if x.visible(s.current_date)]  # 進める前に描いてあった線だけ
        averages = list(chart.indicators)

        def stop(session: pr.Session) -> str:
            today = session.current_date
            upto = [b for b in bars if b.date <= today][-400:]  # 先の足は渡さない
            return jp.check(conditions, self._settled_text(session.current), shapes, averages, upto)

        rejected = self._rejected_note(self.advance(bars))
        reason = stop(s)
        count = 1
        if not reason and conditions.most > 1:
            more, reason = s.run(bars, self.costs, stop, conditions.most - 1, self.rate)
            count += more
        self.save(s)
        self.window.current = self.symbol()
        self.window.reload(keep_width=True)
        self.window.chart.setFocus()
        step = "本" if s.hourly else "日"
        text = f"{count:,}{step}進み、{hr.full(s.current)} で止まりました（{reason}）"
        self.window.status.setText(text)
        self._tell(rejected + self._reserve_note() + self._margin_note())
        return count, reason

    def ask_run(self) -> None:
        """「条件で進める」の画面を出す。"""
        if not self.active:
            return
        from .jump_dialog import JumpDialog
        dialog = JumpDialog(self.conditions(), len(self.waiting()), self.hourly, self.window)
        if dialog.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return
        conditions = dialog.conditions()
        self.set_conditions(conditions)
        try:
            self.run_until(conditions)
        except ValueError as e:
            self.save(self.session)
            self.window.reload(keep_width=True)
            self.warn(str(e))

    def previous_day(self) -> None:
        if not self.active:
            return
        try:
            self._check_split()
            self.session.back()
        except ValueError as e:
            self.warn(str(e))
            return
        self.save(self.session)
        self.clear_order()
        same = self.window.current and self.window.current.symbol == self.session.symbol
        self.window.current = self.symbol()
        self.window.reload(keep_width=bool(same))

    def jump(self, date: dt.date) -> int:
        """date まで進む。途中は「何もしない」。進んだ足の数を返す。"""
        if self.active:
            self._check_split()
        count, done, notes = 0, [], []
        bars = self.bars(self.session, False) if self.active else []
        end = hr.end_of_day(date, self.session.fx) if self.hourly else date
        bars = [b for b in bars if self.session.current_date < b.date <= end]
        try:
            for _bar in bars:
                day = self.advance(bars, save=False)
                notes += self._rejected_note(day)
                count += 1
                done += [f"{hr.full(self.session.current)} {text}" for text in self._settled_text(self.session.current)]
        finally:
            if count:
                self.save(self.session)
        self.window.current = self.symbol()
        self.window.reload()
        if done:
            self.window.status.setText("予約注文: " + "／".join(done))
            notes.append(("途中で、予約注文に動きがありました", "<br>".join(map(escape, done[:10]))
                          + (f"<br>ほか{len(done) - 10}件" if len(done) > 10 else "")))
        if self.active:
            self._tell(notes + self._margin_note())
        return count

    def deposit(self, amount: float) -> None:
        self.session.deposit(amount)
        self.save(self.session)
        self.refresh()
        self._show_order()  # 資金不足の知らせを計算し直す
        self.window.action_box.recheck()

    def end(self) -> None:
        last = self.bars(self.session)[-1]
        self.session.finish(last.close, self.rate(last.date))
        self.save(self.session)
        self.clear_order()
        self.refresh()
        self.window.update_action_box()

    def close_session(self) -> None:
        """取引を閉じて、普通のチャートに戻る（記録は残る）。"""
        self._open(None)

    # --- 画面の表示 ---

    def notes(self, symbol: Symbol, dates: list):
        """売買の印と理由メモを付ける足。dates はチャートの足で、練習と違う種類の足でもよい。"""
        s = self.session
        if s is None or symbol.symbol != s.symbol:
            return [], []

        def spot(text: str, last: bool) -> list:
            i = hr.find(dates, hr.parse(text), s.fx, last)
            return [] if i is None else [dates[i]]

        marks = [(t, 1 if d.order > 0 else -1) for d in s.fills() for t in spot(d.fill_date, False)]
        memos = [(t, d.memo) for d in s.days if d.memo for t in spot(d.date, True)]
        return marks, memos

    _step_name = "1日"

    def _name_steps(self) -> None:
        """進むボタンの文字を、練習の足に合わせる。"""
        one, box = "1時間" if self.hourly else "1日", self.window.action_box.buttons
        box["back"].setText(f"◀ {one}戻る")
        box["next"].setText(f"{one}進める ▶")
        self.panel.next.setText("次の1時間へ (→)" if self.hourly else "次の日へ (→)")
        self.window.ribbon.buttons["次の日へ →"].setText("次の1時間へ →" if self.hourly else "次の日へ →")
        if one != self._step_name:  # 利用者が変えた幅を、進むたびに戻さない
            self._step_name = one
            self.panel.history.setColumnWidth(0, 104 if self.hourly else 68)

    def refresh(self) -> None:
        p, s = self.panel, self.session
        for w in (p.buy, p.sell, p.nothing, p.quantity, p.memo, p.next, p.end):
            w.setEnabled(self.active)
        p.history.clear()
        self.method_days = {}
        self._show_methods()
        self._name_steps()
        if s is None:
            p.rule_label.clear()
            p.summary.setText("始めたい日のローソク足を右クリックして「ここを練習開始日とする」を選んでください。")
            p.order_label.clear()
            p.position.setText("練習を始めると、買いと売りの建玉の状態と助言がここに出ます。")
            self.window.show_account("―", "―", "―")
            self.window.action_box.show_total(0)
            self.window.action_box.show_gain(None)
            self.window.action_box.show_holdings()
            self.window.chart.set_level(None)
            self.window.chart.set_reserves([])
            return
        a = s.account(self.costs)
        bars = self.bars(s)
        price = s.final_price if s.ended else bars[-1].close
        rate = s.final_rate if s.ended else self.rate(bars[-1].date)
        profit = s.profit(price, rate, self.costs)
        head = f"{s.code} {s.name}：" + (f"{hr.full(s.ended)} に終了しました" if s.ended else "練習中") \
            + ("（1時間足）" if s.hourly else "")
        p.summary.setText(
            f"<b>{head}</b><br>損益：<b>{profit:+,.0f}円</b>"
            f"（実現 {a.realized:+,.0f}、手数料 {a.fees:,.0f}、税金 {a.tax:,.0f}"
            + (f"、金利・貸株料 {a.interest:,.0f}" if a.interest else "") + "）"
            + (f"<br>{self.margin_text()}" if self.margin_text() else ""))
        self.window.show_account(hr.full(s.current), f"{a.cash:,.0f}円",
                                 f"{a.equity(price, rate, s.fx):,.0f}円")
        cost = sum(abs(lot[1]) * lot[2] * lot[3] for lot in a.lots)
        gain = a.unrealized(price, rate, s.fx)
        self.window.action_box.show_total(profit, profit / a.deposited if a.deposited else 0.0)
        self.window.action_box.show_gain(gain if a.lots else None, gain / cost if cost else 0.0)
        self.window.action_box.show_holdings()
        if self.window.current is not None:
            self.window.chart.set_level(self.break_even(self.window.current))
        judged = self._judge() if self.rule_mode != "非表示" else {}
        p.history.setColumnHidden(4, not judged)
        chosen = self.book.find_method(s.method)
        if chosen and s.days:
            self.method_days = md.review(s, bars, self.costs, chosen, rate=self.rate).days
        p.history.setColumnHidden(6, not self.method_days)
        rows = [(d.date, 0, d) for d in s.days]
        rows += [(r.fill_date or r.cancelled, 1, r) for r in s.reserves if r.fill_date or r.cancelled]
        for _when, _kind, d in sorted(rows, key=lambda x: x[:2], reverse=True):
            if isinstance(d, pr.Reserve):
                p.history.addTopLevelItem(self._reserve_row(d))
                continue
            price_text = f"{d.price:,.5g}" if d.order and not d.rejected else ""
            note = "／".join(t for t in (d.memo, d.rejected) if t)
            mark, tip = "", ""
            if d.date in judged:
                broken = judged[d.date]
                mark = (rl.NG if broken else rl.OK) if self.rule_mode == "表示" \
                    else ("✕" if broken else "○")
                tip = self.words("\n".join(broken)) or rl.OK
            row = QtWidgets.QTreeWidgetItem(
                [hr.full(d.date)[2:], d.action,
                 f"{abs(d.order):,}" if d.order else "", price_text, mark, note, ""])
            if d.date in self.method_days:
                off = self.method_days[d.date]
                row.setText(6, "違う" if off else "型どおり")
                row.setToolTip(6, fonts.tip(self.words("\n".join(off))) or "型どおり")
            row.setToolTip(4, fonts.tip(tip))
            row.setToolTip(5, fonts.tip(note))
            p.history.addTopLevelItem(row)
        self.show_reserves()
        self._show_order()

    def _reserve_row(self, r: pr.Reserve) -> QtWidgets.QTreeWidgetItem:
        """取引の一覧の、予約注文の行。日付は約定した（終わった）足。"""
        done = r.fill_date and not r.rejected
        note = f"{hr.full(r.placed)[2:]}に予約（{ps.price_text(self.session, r.price)}）"
        if r.fill_date and r.rejected:
            note += f"／約定せず: {r.rejected}"
        elif r.cancelled:
            note += f"／{r.why}"
        if r.memo:
            note += f"／{r.memo}"
        row = QtWidgets.QTreeWidgetItem(
            [hr.full(r.fill_date or r.cancelled)[2:], r.action if done or r.fill_date else f"{r.action}（終了）",
             f"{abs(r.order):,}", f"{r.fill_price:,.5g}" if done else "", "", note, ""])
        row.setToolTip(5, fonts.tip(note))
        return row

    # --- 確認や入力の画面 ---

    def warn(self, text: str) -> None:
        QtWidgets.QMessageBox.warning(self.window, "練習", text)

    def start_at(self, date: dt.date) -> None:
        """チャートの右クリックで選んだ日を、練習開始日にする。"""
        try:
            if self.active and not self._confirm(
                    "今の練習は保存して（「取引の一覧」から再開できます）、"
                    f"{hr.full(date)} から新しい練習を始めますか？"):
                return
            amount = self.next_amount or self._ask_amount("架空口座への入金", 1_000_000)
            if amount:
                self.start(date, amount, keep_width=True)
                self.next_amount = None
        except ValueError as e:
            self.warn(str(e))

    def ask_funds(self) -> None:
        """架空資金の入金。練習中は追加の入金、始める前は最初の資金を決める。"""
        if self.active:
            self.ask_deposit()
            return
        amount = self._ask_amount("架空資金の入金", self.next_amount or 1_000_000)
        if amount:
            self.next_amount = amount
            self.window.status.setText(f"次に始める練習の資金を {amount:,}円 にしました。")

    def _confirm(self, text: str) -> bool:
        return QtWidgets.QMessageBox.question(self.window, "確認", text) \
            == QtWidgets.QMessageBox.StandardButton.Yes

    def _ask_amount(self, title: str, initial: int) -> Optional[int]:
        amount, ok = QtWidgets.QInputDialog.getInt(
            self.window, title, "金額（円）", initial, 1, 2_000_000_000, 100_000)
        return amount if ok else None

    def ask_start(self, date: dt.date) -> None:
        """開始日のボタン。練習中なら、その日まで進む。"""
        try:
            if self.active:
                if date <= hr.day_of(self.session.current_date, self.session.fx):
                    self.warn("練習日より前には戻れません。")
                elif self._confirm(f"{date:%Y/%m/%d} まで進みます。"
                                   + ("入力中の注文は、次の足で出します。その後は" if self.panel.quantity.value() else "途中は")
                                   + "「何もしない」になります。よろしいですか？"):
                    self.jump(date)
                return
            amount = self._ask_amount("架空口座への入金", 1_000_000)
            if amount:
                self.start(date, amount)
        except ValueError as e:
            self.warn(str(e))

    def ask_deposit(self) -> None:
        if self.active:
            amount = self._ask_amount("追加の入金", 100_000)
            if amount:
                self.deposit(amount)

    def ask_end(self) -> None:
        if not self.active:
            return
        held = self.session.account(self.costs).lots
        text = "保有が残っていますが終了しますか？" if held else "この取引を終了しますか？"
        if self._confirm(text):
            self.end()

    def end_practice(self) -> None:
        """「練習を終了する」。保存するかを尋ねて、最初の状態に戻す。記録は取引の一覧にも残る。"""
        self.window.documents.finish_practice()

    def choose_session(self) -> None:
        sessions = self.files.load_all()
        names = ["（練習を閉じて、普通のチャートに戻る）"] + [
            f"{n}. {s.code} {s.name}　{hr.full(s.start)} 〜 {hr.full(s.ended) if s.ended else hr.full(s.current) + '（練習中）'}"
            f"{'　1時間足' if s.hourly else ''}"
            for n, s in enumerate(sessions, 1)]
        name, ok = QtWidgets.QInputDialog.getItem(
            self.window, "取引の一覧", "開く取引", names, 0, False)
        if ok:
            i = names.index(name)
            self._open(sessions[i - 1] if i else None)

    def edit_costs(self) -> None:
        dialog = CostsDialog(self.costs, self.window)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self.costs = dialog.result_costs
            pr.save_costs(self.costs_file, self.costs)
            self.refresh()

    def cycle_memo_mode(self) -> None:
        self.memo_mode = MEMO_MODES[(MEMO_MODES.index(self.memo_mode) + 1) % len(MEMO_MODES)]
        self.window.reload(keep_width=True)
        self.window.settings.setValue("memo_mode", self.memo_mode)
        self.window.status.setText(f"理由メモの表示: {self.memo_mode}")

    # --- 取引ルールとコツ帳 ---

    def save_book(self) -> None:
        rl.save_rulebook(self.book_file, self.book)
        self.refresh()

    def edit_rules(self) -> None:
        dialog = RulesDialog(self.book, self.window)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self.book.text, self.book.rules = dialog.text, dialog.rules
            self.save_book()

    def edit_notes(self) -> None:
        dialog = NotesDialog(self.book.notes, self.window)
        dialog.exec()
        self.book.notes = dialog.notes
        self.save_book()

    def cycle_rule_mode(self) -> None:
        self.rule_mode = RULE_MODES[(RULE_MODES.index(self.rule_mode) + 1) % len(RULE_MODES)]
        self.refresh()
        self.window.settings.setValue("rule_mode", self.rule_mode)
        self.window.status.setText(f"ルール適合の表示: {self.rule_mode}")

    # --- 記録ファイル ---

    def _save_path(self, name: str, kind: str) -> Optional[Path]:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self.window, "書き出し", str(Path.home() / "Documents" / name), kind)
        return Path(path) if path else None

    def export_record(self) -> None:
        if self.session is None:
            self.warn("保存する取引を開いてください。")
            return
        s = self.session
        path = self._save_path(f"取引_{s.code.replace('/', '')}_{s.start[:10]}.json", "記録ファイル (*.json)")
        if path:
            data = {**s.to_dict(), "rulebook": self.book.to_dict()}
            path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    def export_all(self) -> None:
        path = self._save_path("取引_すべて.json", "記録ファイル (*.json)")
        if path:
            data = {"sessions": [s.to_dict() for s in self.files.load_all()],
                    "rulebook": self.book.to_dict(),
                    "drawings": self.window.shape_book.to_dict(),
                    "techniques": self.library.to_dict(),
                    "settings": {**self.window.settings_dict(), "costs": asdict(self.costs)}}
            path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    def export_for_ai(self) -> None:
        if self.session is None:
            self.warn("書き出す取引を開いてください。")
            return
        s = self.session
        path = self._save_path(f"AI評価_{s.code.replace('/', '')}_{s.start[:10]}.txt", "テキスト (*.txt)")
        if path:
            with_notes = bool(self.book.notes) and self._confirm(
                "コツ帳の内容を「評価の観点」として付けますか？")
            text = pr.export_text(s, self.bars(s, False), self.costs, self.book,
                                  with_notes, self.rate_for(s))
            path.write_text(text, encoding="utf-8")

    def import_records(self, path: Path, overwrite) -> int:
        """記録ファイルを読み込む。overwrite(session) が True なら同じ取引を上書きする。"""
        data = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("このアプリの記録ファイルではありません。")
        items: List[dict] = data["sessions"] if "sessions" in data else [data]
        if not isinstance(items, list) or not all(isinstance(d, dict) for d in items):
            raise ValueError("このアプリの記録ファイルではありません。")
        # 全部読めてから保存する
        sessions = [pr.Session.from_dict({k: v for k, v in d.items() if k != "rulebook"})
                    for d in items]
        book = rl.Rulebook.from_dict(data["rulebook"]) if "rulebook" in data else None
        drawings = ShapeBook.parse(data["drawings"]) if "drawings" in data else {}
        if "techniques" in data:
            self.library.merge(data["techniques"])
        count = 0
        for s in sessions:
            if not self.files.exists(s.id) or overwrite(s):
                self.save(s)
                count += 1
        if book:
            self.book.merge(book)
            self.save_book()
        if drawings:
            self.window.shape_book.merge(drawings)
        return count

    def import_settings(self, path: Path) -> bool:
        """「すべて書き出し」のファイルから、インジケータ・手数料・画面配置を取り込む。"""
        data = json.loads(path.read_text(encoding="utf-8"))
        data = data.get("settings") if isinstance(data, dict) else None
        if not data or not self._confirm("インジケータ・手数料・画面配置の設定も、このファイルの内容に置き換えますか？"):
            return False
        costs = pr.costs_from_dict(data["costs"])
        self.window.apply_settings(data)
        self.costs = costs
        pr.save_costs(self.costs_file, costs)
        return True

    def ask_import(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self.window, "記録ファイルの読み込み", str(Path.home() / "Documents"), "記録ファイル (*.json)")
        if not path:
            return
        try:
            count = self.import_records(Path(path), lambda s: self._confirm(
                f"{s.code} {hr.full(s.start)} からの取引はすでにあります。上書きしますか？"))
            self.import_settings(Path(path))
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            self.warn(f"読み込めませんでした: {e}")
            return
        if self.session is not None:
            self._open(next((s for s in self.files.load_all() if s.id == self.session.id), None))
        self.window.reload(keep_width=True)
        self.window.status.setText(f"{count}件の取引を読み込みました。「取引の一覧」から開けます。")
