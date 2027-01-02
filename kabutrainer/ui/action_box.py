"""練習中にチャートの上に出る、大きな操作ボタンの箱。一番上に全体の損益と含み損益、一番下に保有中の建玉を出す。

「買う」「売る」を押すと、箱の下の方に続きの選択肢や株数の欄が出る。株は、現物か信用取引かも選ぶ。
選んだ内容は注文になり、「1日進める」で次の日の始値で約定する。
「予約注文」では指値・逆指値を置き、「条件で進める」では、決めたことが起きるまで進める。
"""
from __future__ import annotations

from typing import Optional

from PySide6 import QtCore, QtWidgets

from ..hourly import full, short
from ..position import price_text
from ..practice import LIMIT, STOP
from .floating_box import FloatingBox
from . import fonts

# (名前, 表示, 色)。並びは左上から右へ
BUTTONS = (("back", "◀ 1日戻る", "#6b7280"), ("next", "1日進める ▶", "#2c8a4b"),
           ("buy", "買う", "#d6303a"), ("sell", "売る", "#1f6fc4"))
HOVER = "#dbeafe"
# 予約注文の種類: (表示, 買い +1 / 売り -1, 指値か逆指値, 説明)
RESERVE_CHOICES = (
    ("指値で買う（下がったら買う）", 1, LIMIT, "この値段まで下がったら買う"),
    ("逆指値で買う（上がったら買う）", 1, STOP, "この値段まで上がったら買う"),
    ("指値で売る（上がったら売る）", -1, LIMIT, "この値段まで上がったら売る（利益確定など）"),
    ("逆指値で売る（下がったら売る）", -1, STOP, "この値段まで下がったら売る（損切りなど）"),
)
COMPACT_SCALE = (9, 1.2, 1.0, 0.75)    # 詰め方ごとの、箱の中の文字の倍率の上限
GAIN, LOSS, EVEN = "#d6303a", "#1f6fc4", "#555555"  # 前日比と同じく、プラスは赤、マイナスは青


def _button(text: str, slot=None, height: int = 34) -> QtWidgets.QPushButton:
    b = QtWidgets.QPushButton(text)
    b.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
    b.setAutoDefault(False)
    b.setMinimumHeight(height)
    fonts.style(b,
        "QPushButton { background:white; color:black; border:2px solid #999; border-radius:8px;"
        "font-size:15px; font-weight:bold; padding:2px 8px; }"
        f"QPushButton:hover {{ background:{HOVER}; border-color:#1f6fc4; }}"
        "QPushButton:disabled { color:#aaa; }")
    if slot:
        b.clicked.connect(lambda _=False: slot())
    return b


BUY_COLOR, SELL_COLOR = BUTTONS[2][2], BUTTONS[3][2]
DECIDE_HOVER = {BUY_COLOR: "#b0202a", SELL_COLOR: "#15569c"}


def paint_decide(b: QtWidgets.QPushButton, side: int) -> None:
    """押すと注文が決まるボタンを、買いは赤、売りは青の塗りつぶしで目立たせる。"""
    color = BUY_COLOR if side > 0 else SELL_COLOR
    fonts.style(b,
        f"QPushButton {{ background:{color}; color:white; border:2px solid {color}; border-radius:8px;"
        "font-size:16px; font-weight:bold; padding:2px 8px; }"
        f"QPushButton:hover {{ background:{DECIDE_HOVER[color]}; border-color:{DECIDE_HOVER[color]}; }}"
        "QPushButton:pressed { padding-top:4px; }"
        "QPushButton:disabled { background:#d9d9d9; border-color:#d9d9d9; color:#888; }")


class Holdings(QtWidgets.QScrollArea):
    """保有中の建玉の一覧。入りきらないときは字を小さくし、次に1件を1行にまとめ、行の間を詰める。

    それでも入らなければ、その旨を出して、中で上下に動かせるようにする。
    """

    # (株数と損益の字の大きさ, 1行にまとめるか)。最後は行の間も詰める
    SIZES = ((22, False), (18, False), (15, False), (15, True), (13, True))

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("holdings")
        self.setStyleSheet("#holdings { background:white; border:none; border-top:2px solid #999; }")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.label = QtWidgets.QLabel()
        self.label.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.label.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        self.label.setStyleSheet("background:white; color:black;")
        self.setWidget(self.label)
        self.lots: list = []
        self.reserves: list = []
        self.unit = "株"
        self.scale = fonts.scale
        self._fitted: tuple = (None, 0)     # 前に測ったときの中身と、その高さ

    def show_lots(self, lots: list, unit: str, reserves: Optional[list] = None) -> None:
        """lots は (買い +1 / 売り建て -1, 建てた日, 数量, 価格の文字, 今の損益, 呼び名)。

        reserves は予約注文の説明の文字。
        """
        self.lots, self.unit, self.reserves = lots, unit, list(reserves or [])

    def _html(self, size: int, single: bool, more: bool = False) -> str:
        small = max(12, size - 7)
        gap = 1 if size < 15 else 4
        head = f"<div style='font-size:14px; font-weight:bold; color:#333;'>保有中の建玉" \
               f"{f'：{len(self.lots)}件' if self.lots else '：なし'}{'（上下に動かせます）' if more else ''}</div>"
        rows = ""
        for sign, date, qty, price, gain, name in self.lots:
            side, color = (name, GAIN if sign > 0 else LOSS)
            amount = round(gain)
            tone = GAIN if amount > 0 else LOSS if amount < 0 else EVEN
            when = short(date)
            rows += (
                f"<tr><td style='padding-top:{gap}px; font-size:{size}px; font-weight:800; color:{color};'>"
                f"{side} {qty:,}{self.unit}"
                + (f"<span style='font-size:{small}px; font-weight:normal; color:#333;'>　{when} {price}</span>"
                   if single else "") + "</td>"
                f"<td align='right' style='padding-top:{gap}px; font-size:{size}px; font-weight:800; color:{tone};'>"
                f"{f'{amount:+,}' if amount else '0'}円</td></tr>")
            rows += "" if single else (
                f"<tr><td colspan='2' style='font-size:{small}px; color:#333;'>"
                f"{when} に {price} で{name}</td></tr>")
        waiting = ""
        if self.reserves:
            waiting = (f"<div style='margin-top:6px; font-size:14px; font-weight:bold; color:#333;'>"
                       f"予約中の注文：{len(self.reserves)}件</div>"
                       + "".join(f"<div style='font-size:{small + 1}px; color:#333;'>{text}</div>"
                                 for text in self.reserves))
        return fonts.sized(head + (f"<table width='100%' cellspacing='0' cellpadding='0'>{rows}</table>" if rows else "")
                           + waiting, self.scale)

    def fit(self, width: int, room: int, scale: float = 0) -> None:
        """幅 width、高さ room までに収める。scale は文字の倍率。"""
        self.scale = scale or fonts.scale
        key = (width, room, self.scale, self.unit, tuple(self.lots), tuple(self.reserves))
        if key == self._fitted[0]:      # 何百件もあると測るのに時間がかかるので、同じなら測り直さない
            self.setFixedHeight(self._fitted[1])
            return
        sizes = self.SIZES
        if (len(self.lots) + len(self.reserves)) * fonts.px(sizes[-1][0], self.scale) > room:   # どう詰めても入らない
            sizes, size, single = (), *sizes[-1]
            height = max(room, 70)
        for size, single in sizes:
            self.label.setText(self._html(size, single))
            height = self.label.heightForWidth(width) if self.label.hasHeightForWidth() else self.label.sizeHint().height()
            if height + 4 <= room:
                break
        else:
            self.label.setText(self._html(size, single, True))
        self._fitted = key, min(height + 4, max(room, 70))
        self.setFixedHeight(self._fitted[1])


class LotRow(QtWidgets.QFrame):
    """建玉1つ分。マウスを重ねると選択状態になり、クリックするとその株数を注文にする。"""

    clicked = QtCore.Signal()

    def __init__(self, date: str, qty: int, price: float, gain: float, unit: int, name: str = "") -> None:
        super().__init__()
        self.setObjectName("lot")
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            "#lot { background:white; border:2px solid #ccc; border-radius:8px; }"
            f"#lot:hover {{ background:{HOVER}; border-color:#1f6fc4; }}")
        text = QtWidgets.QLabel(
            f"{full(date)}　{price:,.5g}　{qty:,}株{f'（{name}）' if name else ''}<br>今なら {gain:+,.0f}円")
        fonts.style(text, "color:black; font-size:13px;")
        text.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.quantity = QtWidgets.QSpinBox()
        self.quantity.setRange(min(unit, qty), qty)
        self.quantity.setSingleStep(unit)
        self.quantity.setGroupSeparatorShown(True)
        self.quantity.setValue(qty)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        layout.addWidget(text, 1)
        layout.addWidget(self.quantity)

    def mousePressEvent(self, ev) -> None:
        ev.accept()  # 箱が動かないようにする

    def mouseReleaseEvent(self, ev) -> None:
        ev.accept()
        if ev.button() == QtCore.Qt.MouseButton.LeftButton and self.rect().contains(ev.position().toPoint()):
            self.clicked.emit()


class ActionBox(FloatingBox):
    resized = QtCore.Signal()  # 中身が変わって大きさが変わった

    def __init__(self, parent: QtWidgets.QWidget, practice) -> None:
        super().__init__(parent, "actions", "練習の操作")
        self.practice = practice
        self.total, self.gain = QtWidgets.QLabel(), QtWidgets.QLabel()
        for label in (self.total, self.gain):
            label.setTextFormat(QtCore.Qt.TextFormat.RichText)
            label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.compact = 0        # 場所が足りないときの詰め方。1 は小さめ、2 は主なボタンも横1列、3 はほかのボタンも1列
        self.money = QtWidgets.QBoxLayout(QtWidgets.QBoxLayout.Direction.TopToBottom)
        self.money.setSpacing(6)
        self.money.addWidget(self.total)
        self.money.addWidget(self.gain)
        self._money = {}
        self.show_total(0)
        self.show_gain(None)
        grid = self.grid = QtWidgets.QGridLayout()
        grid.setSpacing(8)
        self.buttons = {}
        for n, (name, text, color) in enumerate(BUTTONS):
            button = QtWidgets.QPushButton(text)
            button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            button.setAutoDefault(False)
            button.setMinimumSize(140, 48)
            fonts.style(button,
                f"QPushButton {{ background:{color}; color:white; border:none; border-radius:8px;"
                "font-size:18px; font-weight:bold; }"
                "QPushButton:pressed { padding-top:3px; }")
            grid.addWidget(button, n // 2, n % 2)
            self.buttons[name] = button
        more = self.more = QtWidgets.QHBoxLayout()
        more.setSpacing(8)
        self.reserve = _button("予約注文", lambda: self.open("reserve" if self.page != "reserve" else ""))
        self.reserve.setToolTip("指値・逆指値の注文を置きます。値段に届いた足の中で約定します")
        self.run = _button("条件で進める ▶▶")
        self.run.setToolTip("予約注文の約定や、線に触れるまで、「何もしない」で進めます")
        more.addWidget(self.reserve, 1)
        more.addWidget(self.run, 1)
        self.area = QtWidgets.QVBoxLayout()  # 「買う」「売る」の続き
        self.order = QtWidgets.QLabel()
        self.order.setWordWrap(True)
        fonts.style(self.order, "color:black; font-size:14px; font-weight:bold;")
        self.order.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.cancel = _button("注文を取り消す")
        self.finish = _button("練習を終了する")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 10)
        layout.setSpacing(6)
        layout.addLayout(self.money)
        layout.addWidget(self.title)
        layout.addLayout(grid)
        layout.addLayout(more)
        layout.addLayout(self.area)
        layout.addWidget(self.order)
        ends = self.ends = QtWidgets.QHBoxLayout()  # 横に並べて、建玉を出す場所を空ける
        ends.setSpacing(8)
        ends.addWidget(self.cancel, 1)
        ends.addWidget(self.finish, 1)
        layout.addLayout(ends)
        self.held = Holdings()
        layout.addWidget(self.held)
        self.page = ""
        self.choices: dict = {}
        self.rows: list = []
        self.quantity = None
        # 窓の大きさのほか、上のバーの高さが変わったときも、チャートの広さに合わせ直す
        self._refit = QtCore.QTimer(self)
        self._refit.setSingleShot(True)
        self._refit.timeout.connect(self.fit)
        parent.installEventFilter(self)

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QtCore.QEvent.Type.Resize and watched is self.parentWidget():
            self._refit.start(0)
        return False

    def show_gain(self, value: Optional[float], percent: float = 0.0) -> None:
        """含み損益。保有がなければ value は None。"""
        name = "含み損" if round(value or 0) < 0 else "含み益"
        self._show_money(self.gain, name, "保有なし" if value is None else f"{percent:+.2%}", value or 0)

    def show_total(self, value: float, percent: float = 0.0) -> None:
        """練習を始めてからの損益。確定した分と含み損益の合計で、percent は入金額に対する割合。"""
        self._show_money(self.total, "全体の損益", f"{percent:+.2%}", value)

    def _show_money(self, label: QtWidgets.QLabel, name: str, note: str, value: float) -> None:
        self._money[label] = name, note, value
        amount = round(value)
        color = GAIN if amount > 0 else LOSS if amount < 0 else EVEN
        number = f"{amount:+,}" if amount else "0"
        small, big = (12, 20) if self.compact else (14, 32)
        label.setText(fonts.sized(
            f"<span style='color:#333; font-size:{small}px; font-weight:bold;'>{name}</span>"
            f"<span style='color:{color}; font-size:{small}px;'>　{note}</span><br>"
            f"<span style='color:{color}; font-size:{big}px; font-weight:800;'>{number}円</span>", self._limit()))

    def show_holdings(self) -> None:
        """保有中の建玉をすべて、箱のいちばん下に出す。"""
        practice, lots = self.practice, []
        if practice.session is not None:
            now = practice.latest_price()
            fx = practice.session.fx
            sides = ((1, None, "買い"), (-1, None, "売り")) if fx else \
                ((1, False, "現物買い"), (1, True, "信用買い"), (-1, None, "信用売り"))
            for sign, credit, name in sides:
                lots += [(sign, date, qty, price_text(practice.session, cost),
                          practice.lot_gain(sign, qty, cost, rate, now), name)
                         for date, qty, cost, rate in practice.holdings(sign, credit)]
        reserves = [practice.reserve_label(r) for r in practice.waiting()]
        self.held.show_lots(lots, "通貨" if practice.session is not None and practice.session.fx else "株", reserves)
        self.fit()

    # --- 「買う」「売る」の続き ---

    def open(self, page: str) -> None:
        """page は buy / sell / 空（閉じる）。"""
        self._clear()
        self.page = page
        fx = self.practice.session is not None and self.practice.session.fx
        if page == "buy" and fx:
            if self.practice.holdings(-1):
                self._choice("new", "新規に買う", lambda: self._ask(1, "open", "買う"))
                self._choice("cover", "売り建てを買い戻す", lambda: self._lots(-1))
            else:
                self._ask(1, "open", "買う")
        elif page == "buy":
            self._choice("new", "現物で買う", lambda: self._ask(1, "open", "買う"))
            self._choice("credit", "信用で買う（信用買い）", lambda: self._ask(1, "open", "信用で買う", True))
            if self.practice.holdings(-1):
                self._choice("cover", "信用売りを買い戻す", lambda: self._lots(-1))
        elif page == "sell" and fx:
            self._choice("new", "新規に売る", lambda: self._ask(-1, "open", "新規に売る"))
            self._choice("held", "保有中の買いを売る", lambda: self._lots(1)).setEnabled(
                bool(self.practice.holdings(1)))
        elif page == "sell":
            self._choice("held", "保有中の現物株を売る", lambda: self._lots(1, False)).setEnabled(
                bool(self.practice.holdings(1, False)))
            if self.practice.holdings(1, True):
                self._choice("repay", "信用買いを返済売りする", lambda: self._lots(1, True))
            self._choice("new", "信用で新規に売る（信用売り）", lambda: self._ask(-1, "open", "信用で売る", True))
        elif page == "reserve":
            self._reserve_form()
        self.fit()

    def _clear(self) -> None:
        while self.area.count():
            widget = self.area.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self.choices, self.rows, self.quantity = {}, [], None
        self.practice.balloon.dismiss()

    def _choice(self, name: str, text: str, slot, height: int = 40) -> QtWidgets.QPushButton:
        button = _button(text, slot, height)
        self.area.addWidget(button)
        self.choices[name] = button
        return button

    def _ask(self, side: int, mode: str, label: str, credit: bool = False) -> None:
        """株数を入力する欄。"""
        self._clear()
        unit = self.practice.session.unit
        self.quantity = QtWidgets.QSpinBox()
        self.quantity.setRange(unit, 100_000_000)
        self.quantity.setSingleStep(unit)
        self.quantity.setGroupSeparatorShown(True)
        self.quantity.setSuffix(" 通貨" if self.practice.session.fx else " 株")
        self.quantity.setValue(unit)
        self.quantity.setMinimumHeight(30)
        row = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        text = QtWidgets.QLabel(f"{label}数")
        fonts.style(text, "color:black; font-size:14px;")
        layout.addWidget(text)
        layout.addWidget(self.quantity, 1)
        self.area.addWidget(row)
        paint_decide(self._choice("ok", f"この数で{label}", lambda: self._confirm(side, mode, credit), 44), side)
        self.fit()
        self.asking = (side, mode, credit)
        self.quantity.valueChanged.connect(lambda _: self.recheck())
        self.recheck()
        self.quantity.setFocus()
        self.quantity.selectAll()

    def recheck(self) -> None:
        """株数の欄が出ていれば、資金が足りるかを調べ直す。"""
        if self.quantity is not None:
            self._check(*self.asking)

    def _check(self, side: int, mode: str, credit: bool = False) -> bool:
        """資金が足りなければ、株数の欄のそばに出して、決定できないようにする。"""
        text = self.practice.check_funds(side, self.quantity.value(), mode, credit)
        self.choices["ok"].setEnabled(not text)
        self.quantity.setStyleSheet("background:#ffe3e3; color:#d6303a; font-weight:bold;" if text else "")
        if text:
            self.practice.balloon.point(self.quantity, self, "資金が足りません", text)
        else:
            self.practice.balloon.dismiss()
        return not text

    def moveEvent(self, ev) -> None:
        super().moveEvent(ev)
        self.practice.balloon.follow()

    def _confirm(self, side: int, mode: str, credit: bool = False) -> None:
        self.quantity.interpretText()
        if not self._check(side, mode, credit):
            return
        try:
            self.practice.set_order(side, self.quantity.value(), mode, credit=credit)
        except ValueError as e:
            self.practice.warn(str(e))
            return
        self._done()

    def _lots(self, sign: int, credit: Optional[bool] = None) -> None:
        """保有の一覧。重ねて選び、クリックで注文にする。credit は株の買いの、現物 (False) か信用 (True)。"""
        self._clear()
        practice = self.practice
        inner = QtWidgets.QWidget()
        inner.setStyleSheet("background:white;")
        column = QtWidgets.QVBoxLayout(inner)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        verb = "買い戻す" if sign < 0 else "返済売りする" if credit else "売る"
        now = practice.latest_price()
        name = "" if practice.session.fx else "信用売り" if sign < 0 else "信用買い" if credit else "現物"
        for date, qty, cost, cost_rate in practice.holdings(sign, credit):
            gain = practice.lot_gain(sign, qty, cost, cost_rate, now)
            row = LotRow(date, qty, cost, gain, practice.session.unit, name)
            row.clicked.connect(lambda s=sign, d=date, r=row: self._pick(s, d, r, bool(credit)))
            column.addWidget(row)
            self.rows.append(row)
        scroll = QtWidgets.QScrollArea()
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        scroll.setFixedHeight(min(170, inner.sizeHint().height() + 2))
        hint = QtWidgets.QLabel(f"{verb}分をクリック（右の欄で数を変えられます）")
        fonts.style(hint, "color:#555; font-size:12px;")
        self.area.addWidget(hint)
        self.area.addWidget(scroll)
        paint_decide(self._choice("all", f"全部{verb}", lambda: self._all(sign, bool(credit)), 40), -sign)
        self.fit()

    # --- 予約注文 ---

    def _row(self, *pairs) -> None:
        """(名前, 欄) を横に並べた1行。"""
        row = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        for label, widget in zip(pairs[::2], pairs[1::2]):
            text = QtWidgets.QLabel(label)
            fonts.style(text, "color:black; font-size:14px;")
            layout.addWidget(text)
            layout.addWidget(widget, 1)
        self.area.addWidget(row)

    def _reserve_form(self) -> None:
        """予約注文の入力欄と、予約中の注文の一覧。"""
        practice = self.practice
        session = practice.session
        self.kind = QtWidgets.QComboBox()
        for n, (label, side, kind, hint) in enumerate(RESERVE_CHOICES):
            self.kind.addItem(label, (side, kind))
            self.kind.setItemData(n, hint, QtCore.Qt.ItemDataRole.ToolTipRole)
        self.mode = QtWidgets.QComboBox()
        self.price = QtWidgets.QDoubleSpinBox()
        self.price.setDecimals(3 if session.fx else 1)
        self.price.setRange(0.001, 1_000_000_000)
        self.price.setGroupSeparatorShown(True)
        self.price.setSingleStep(0.01 if session.fx else 1)
        self.price.setValue(practice.latest_price()[0])
        self.price.setMinimumHeight(30)
        self.amount = QtWidgets.QSpinBox()
        self.amount.setRange(session.unit, 100_000_000)
        self.amount.setSingleStep(session.unit)
        self.amount.setGroupSeparatorShown(True)
        self.amount.setSuffix(" 通貨" if session.fx else " 株")
        self.amount.setMinimumHeight(30)
        self._row("種類", self.kind)
        self._row("建玉", self.mode)
        self._row("値段", self.price, "数量", self.amount)
        self.kind.currentIndexChanged.connect(lambda _: self._kind_changed())
        self.mode.currentIndexChanged.connect(lambda _: self._mode_changed())
        self._choice("place", "予約する", self._place, 44)
        self._kind_changed()
        waiting = practice.waiting()
        if waiting:
            title = QtWidgets.QLabel(f"予約中の注文（{len(waiting)}件）")
            fonts.style(title, "color:#333; font-size:13px; font-weight:bold;")
            self.area.addWidget(title)
        for r in waiting:
            row = QtWidgets.QWidget()
            layout = QtWidgets.QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            text = QtWidgets.QLabel(practice.reserve_label(r))
            text.setToolTip(f"{full(r.placed)} に予約")
            fonts.style(text, "color:black; font-size:13px;")
            layout.addWidget(text, 1)
            cancel = _button("取消", lambda i=r.id: self._cancel(i), 28)
            layout.addWidget(cancel)
            self.area.addWidget(row)
            self.choices[f"cancel-{r.id}"] = cancel

    def _kind_changed(self) -> None:
        side, _kind = self.kind.currentData()
        practice = self.practice
        if "place" in self.choices:
            paint_decide(self.choices["place"], side)
        unit = "通貨" if practice.session.fx else "株"
        self.mode.blockSignals(True)
        self.mode.clear()
        if practice.session.fx:
            held = sum(lot[1] for lot in practice.holdings(-side))  # 決済できる反対側の建玉
            if side > 0:
                self.mode.addItem("新規に買う", ("open", False))
                if held:
                    self.mode.addItem(f"売り建てを買い戻す（{held:,}{unit}）", ("close", False))
            else:
                if held:
                    self.mode.addItem(f"保有を売る（{held:,}{unit}）", ("close", False))
                self.mode.addItem("新規に売る", ("open", False))
        elif side > 0:
            self.mode.addItem("現物で買う", ("open", False))
            self.mode.addItem("信用で買う（信用買い）", ("open", True))
            held = sum(lot[1] for lot in practice.holdings(-1))
            if held:
                self.mode.addItem(f"信用売りを買い戻す（{held:,}{unit}）", ("close", False))
        else:
            for credit, name in ((False, "現物株を売る"), (True, "信用買いを返済売りする")):
                held = sum(lot[1] for lot in practice.holdings(1, credit))
                if held:
                    self.mode.addItem(f"{name}（{held:,}{unit}）", ("close", credit))
            self.mode.addItem("信用で新規に売る（信用売り）", ("open", True))
        self.mode.blockSignals(False)
        self._mode_changed()

    def _mode_changed(self) -> None:
        side, _kind = self.kind.currentData()
        mode, credit = self.mode.currentData()
        if mode == "close":
            held = self.practice.holdings(-side, credit if side < 0 else None)
            self.amount.setValue(sum(lot[1] for lot in held))
        elif not self.amount.value():
            self.amount.setValue(self.practice.session.unit)

    def _place(self) -> None:
        self.amount.interpretText()
        self.price.interpretText()
        side, kind = self.kind.currentData()
        mode, credit = self.mode.currentData()
        try:
            self.practice.place_reserve(side, kind, self.price.value(), self.amount.value(), mode, credit)
        except ValueError as e:
            self.practice.warn(str(e))
            return
        self.open("reserve")  # 一覧を新しくする

    def _cancel(self, reserve_id: str) -> None:
        self.practice.cancel_reserve(reserve_id)
        self.open("reserve")

    def _pick(self, sign: int, date: str, row: LotRow, credit: bool = False) -> None:
        row.quantity.interpretText()
        try:
            self.practice.close_lot(sign, date, row.quantity.value(), credit)
        except ValueError as e:
            self.practice.warn(str(e))
            return
        self._done()

    def _all(self, sign: int, credit: bool = False) -> None:
        self.practice.close_all(sign, credit)
        self._done()

    def _done(self) -> None:
        self.open("")
        self.practice.window.chart.setFocus()

    def _limit(self) -> float:
        """この箱の文字の倍率。詰めるときは、大きくしすぎない。"""
        return min(fonts.scale, COMPACT_SCALE[self.compact])

    def _arrange(self, compact: int) -> QtCore.QSize:
        """並べ方を決めて、建玉の欄を除いた大きさを返す。"""
        if compact != self.compact:
            self.compact = compact
            direction = QtWidgets.QBoxLayout.Direction
            self.money.setDirection(direction.LeftToRight if compact else direction.TopToBottom)
            self.title.setVisible(not compact)
            self.layout().setSpacing(3 if compact else 6)
            self.grid.setSpacing(4 if compact else 8)
            self.more.setSpacing(3 if compact == 3 else 8)
            for button in (self.reserve, self.run, self.cancel, self.finish):
                button.setMinimumHeight(28 if compact else 34)
            columns = 4 if compact >= 2 else 2
            for n, button in enumerate(self.buttons.values()):
                button.setMinimumSize(80 if compact >= 2 else 140, 38 if compact else 48)
                self.grid.addWidget(button, n // columns, n % columns)
            for button in (self.cancel, self.finish):
                (self.more if compact == 3 else self.ends).addWidget(button, 1)
            for label, shown in list(self._money.items()):
                self._show_money(label, *shown)
        fonts.restyle(self, self._limit())
        self.layout().invalidate()
        self.layout().activate()
        return self.layout().totalSizeHint()

    def fit(self) -> None:
        # 表示前の部品は大きさに数えられないので、先に表示してから測る
        for i in range(self.area.count()):
            self.area.itemAt(i).widget().show()
        self.held.setFixedHeight(0)  # ほかの部品の高さを先に決め、残りを建玉に使う
        room = self.parentWidget().height()
        for level in (0, 1, 2, 3):     # 「買う」「売る」などが画面の外に出ないように詰める
            hint = self._arrange(level)
            if hint.height() <= room:
                break
        margins = self.layout().contentsMargins()
        self.held.fit(hint.width() - margins.left() - margins.right() - 4, room - hint.height(), self._limit())
        self.layout().invalidate()
        self.layout().activate()
        self.adjustSize()
        self.resized.emit()
