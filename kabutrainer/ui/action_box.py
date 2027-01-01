"""練習中にチャートの上に出る、大きな操作ボタンの箱。一番上に全体の損益と含み損益、一番下に保有中の建玉を出す。

「買う」「売る」を押すと、箱の下の方に続きの選択肢や株数の欄が出る。
選んだ内容は注文になり、「1日進める」で次の日の始値で約定する。
"""
from __future__ import annotations

from typing import Optional

from PySide6 import QtCore, QtWidgets

from ..position import price_text
from .floating_box import FloatingBox

# (名前, 表示, 色)。並びは左上から右へ
BUTTONS = (("back", "◀ 1日戻る", "#6b7280"), ("next", "1日進める ▶", "#2c8a4b"),
           ("buy", "買う", "#d6303a"), ("sell", "売る", "#1f6fc4"))
HOVER = "#dbeafe"
GAIN, LOSS, EVEN = "#d6303a", "#1f6fc4", "#555555"  # 前日比と同じく、プラスは赤、マイナスは青


def _button(text: str, slot=None, height: int = 34) -> QtWidgets.QPushButton:
    b = QtWidgets.QPushButton(text)
    b.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
    b.setAutoDefault(False)
    b.setMinimumHeight(height)
    b.setStyleSheet(
        "QPushButton { background:white; color:black; border:2px solid #999; border-radius:8px;"
        "font-size:15px; font-weight:bold; padding:2px 8px; }"
        f"QPushButton:hover {{ background:{HOVER}; border-color:#1f6fc4; }}"
        "QPushButton:disabled { color:#aaa; }")
    if slot:
        b.clicked.connect(lambda _=False: slot())
    return b


class Holdings(QtWidgets.QScrollArea):
    """保有中の建玉の一覧。入りきらないときは字を小さくし、次に1件を1行にまとめる。

    それでも入らなければ、その旨を出して、中で上下に動かせるようにする。
    """

    SIZES = ((22, False), (18, False), (15, False), (15, True))  # (株数と損益の字の大きさ, 1行にまとめるか)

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
        self.unit = "株"

    def show_lots(self, lots: list, unit: str) -> None:
        """lots は (買い +1 / 売り建て -1, 建てた日, 数量, 価格の文字, 今の損益)。"""
        self.lots, self.unit = lots, unit

    def _html(self, size: int, single: bool, more: bool = False) -> str:
        small = max(12, size - 7)
        head = f"<div style='font-size:14px; font-weight:bold; color:#333;'>保有中の建玉" \
               f"{f'：{len(self.lots)}件' if self.lots else '：なし'}{'（上下に動かせます）' if more else ''}</div>"
        rows = ""
        for sign, date, qty, price, gain in self.lots:
            side, color = ("買い", GAIN) if sign > 0 else ("売り", LOSS)
            amount = round(gain)
            tone = GAIN if amount > 0 else LOSS if amount < 0 else EVEN
            _year, month, day = date.split("-")
            when = f"{int(month)}/{int(day)}"
            rows += (
                f"<tr><td style='padding-top:4px; font-size:{size}px; font-weight:800; color:{color};'>"
                f"{side} {qty:,}{self.unit}"
                + (f"<span style='font-size:{small}px; font-weight:normal; color:#333;'>　{when} {price}</span>"
                   if single else "") + "</td>"
                f"<td align='right' style='padding-top:4px; font-size:{size}px; font-weight:800; color:{tone};'>"
                f"{f'{amount:+,}' if amount else '0'}円</td></tr>")
            rows += "" if single else (
                f"<tr><td colspan='2' style='font-size:{small}px; color:#333;'>"
                f"{when} に {price} で{'買い' if sign > 0 else '売り建て'}</td></tr>")
        return head + (f"<table width='100%' cellspacing='0' cellpadding='0'>{rows}</table>" if rows else "")

    def fit(self, width: int, room: int) -> None:
        """幅 width、高さ room までに収める。"""
        for size, single in self.SIZES:
            self.label.setText(self._html(size, single))
            height = self.label.heightForWidth(width) if self.label.hasHeightForWidth() else self.label.sizeHint().height()
            if height + 4 <= room:
                break
        else:
            self.label.setText(self._html(size, single, True))
        self.setFixedHeight(min(height + 4, max(room, 70)))


class LotRow(QtWidgets.QFrame):
    """建玉1つ分。マウスを重ねると選択状態になり、クリックするとその株数を注文にする。"""

    clicked = QtCore.Signal()

    def __init__(self, date: str, qty: int, price: float, gain: float, unit: int) -> None:
        super().__init__()
        self.setObjectName("lot")
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.setStyleSheet(
            "#lot { background:white; border:2px solid #ccc; border-radius:8px; }"
            f"#lot:hover {{ background:{HOVER}; border-color:#1f6fc4; }}")
        text = QtWidgets.QLabel(
            f"{date.replace('-', '/')}　{price:,.5g}　{qty:,}株<br>今なら {gain:+,.0f}円")
        text.setStyleSheet("color:black; font-size:13px;")
        text.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.quantity = QtWidgets.QSpinBox()
        self.quantity.setRange(unit, qty)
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
        self.show_total(0)
        self.show_gain(None)
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(8)
        self.buttons = {}
        for n, (name, text, color) in enumerate(BUTTONS):
            button = QtWidgets.QPushButton(text)
            button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            button.setAutoDefault(False)
            button.setMinimumSize(140, 48)
            button.setStyleSheet(
                f"QPushButton {{ background:{color}; color:white; border:none; border-radius:8px;"
                "font-size:18px; font-weight:bold; }"
                "QPushButton:pressed { padding-top:3px; }")
            grid.addWidget(button, n // 2, n % 2)
            self.buttons[name] = button
        self.area = QtWidgets.QVBoxLayout()  # 「買う」「売る」の続き
        self.order = QtWidgets.QLabel()
        self.order.setWordWrap(True)
        self.order.setStyleSheet("color:black; font-size:14px; font-weight:bold;")
        self.order.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.cancel = _button("注文を取り消す")
        self.finish = _button("練習を終了する")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 10)
        layout.setSpacing(6)
        layout.addWidget(self.total)
        layout.addWidget(self.gain)
        layout.addWidget(self.title)
        layout.addLayout(grid)
        layout.addLayout(self.area)
        layout.addWidget(self.order)
        ends = QtWidgets.QHBoxLayout()  # 横に並べて、建玉を出す場所を空ける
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

    def show_gain(self, value: Optional[float], percent: float = 0.0) -> None:
        """含み損益。保有がなければ value は None。"""
        name = "含み損" if round(value or 0) < 0 else "含み益"
        self._show_money(self.gain, name, "保有なし" if value is None else f"{percent:+.2%}", value or 0)

    def show_total(self, value: float, percent: float = 0.0) -> None:
        """練習を始めてからの損益。確定した分と含み損益の合計で、percent は入金額に対する割合。"""
        self._show_money(self.total, "全体の損益", f"{percent:+.2%}", value)

    @staticmethod
    def _show_money(label: QtWidgets.QLabel, name: str, note: str, value: float) -> None:
        amount = round(value)
        color = GAIN if amount > 0 else LOSS if amount < 0 else EVEN
        number = f"{amount:+,}" if amount else "0"
        label.setText(
            f"<span style='color:#333; font-size:14px; font-weight:bold;'>{name}</span>"
            f"<span style='color:{color}; font-size:14px;'>　{note}</span><br>"
            f"<span style='color:{color}; font-size:32px; font-weight:800;'>{number}円</span>")

    def show_holdings(self) -> None:
        """保有中の建玉をすべて、箱のいちばん下に出す。"""
        practice, lots = self.practice, []
        if practice.session is not None:
            now = practice.latest_price()
            for sign in (1, -1):
                lots += [(sign, date, qty, price_text(practice.session, cost), practice.lot_gain(sign, qty, cost, rate, now))
                         for date, qty, cost, rate in practice.holdings(sign)]
        self.held.show_lots(lots, "通貨" if practice.session is not None and practice.session.fx else "株")
        self.fit()

    # --- 「買う」「売る」の続き ---

    def open(self, page: str) -> None:
        """page は buy / sell / 空（閉じる）。"""
        self._clear()
        self.page = page
        if page == "buy":
            if self.practice.holdings(-1):
                self._choice("new", "新規に買う", lambda: self._ask(1, "open", "買う"))
                self._choice("cover", "売り建てを買い戻す", lambda: self._lots(-1))
            else:
                self._ask(1, "open", "買う")
        elif page == "sell":
            self._choice("new", "新規に売る", lambda: self._ask(-1, "open", "新規に売る"))
            self._choice("held", "保有中の株を売る", lambda: self._lots(1)).setEnabled(
                bool(self.practice.holdings(1)))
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

    def _ask(self, side: int, mode: str, label: str) -> None:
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
        text.setStyleSheet("color:black; font-size:14px;")
        layout.addWidget(text)
        layout.addWidget(self.quantity, 1)
        self.area.addWidget(row)
        self._choice("ok", f"この数で{label}", lambda: self._confirm(side, mode))
        self.fit()
        self.asking = (side, mode)
        self.quantity.valueChanged.connect(lambda _: self.recheck())
        self.recheck()
        self.quantity.setFocus()
        self.quantity.selectAll()

    def recheck(self) -> None:
        """株数の欄が出ていれば、資金が足りるかを調べ直す。"""
        if self.quantity is not None:
            self._check(*self.asking)

    def _check(self, side: int, mode: str) -> bool:
        """資金が足りなければ、株数の欄のそばに出して、決定できないようにする。"""
        text = self.practice.check_funds(side, self.quantity.value(), mode)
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

    def _confirm(self, side: int, mode: str) -> None:
        self.quantity.interpretText()
        if not self._check(side, mode):
            return
        try:
            self.practice.set_order(side, self.quantity.value(), mode)
        except ValueError as e:
            self.practice.warn(str(e))
            return
        self._done()

    def _lots(self, sign: int) -> None:
        """保有の一覧。重ねて選び、クリックで注文にする。"""
        self._clear()
        practice = self.practice
        inner = QtWidgets.QWidget()
        inner.setStyleSheet("background:white;")
        column = QtWidgets.QVBoxLayout(inner)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        verb = "売る" if sign > 0 else "買い戻す"
        now = practice.latest_price()
        for date, qty, cost, cost_rate in practice.holdings(sign):
            gain = practice.lot_gain(sign, qty, cost, cost_rate, now)
            row = LotRow(date, qty, cost, gain, practice.session.unit)
            row.clicked.connect(lambda s=sign, d=date, r=row: self._pick(s, d, r))
            column.addWidget(row)
            self.rows.append(row)
        scroll = QtWidgets.QScrollArea()
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setWidgetResizable(True)
        scroll.setWidget(inner)
        scroll.setFixedHeight(min(170, inner.sizeHint().height() + 2))
        hint = QtWidgets.QLabel(f"{verb}分をクリック（右の欄で数を変えられます）")
        hint.setStyleSheet("color:#555; font-size:12px;")
        self.area.addWidget(hint)
        self.area.addWidget(scroll)
        self._choice("all", f"全部{verb}", lambda: self._all(sign), 36)
        self.fit()

    def _pick(self, sign: int, date: str, row: LotRow) -> None:
        row.quantity.interpretText()
        try:
            self.practice.close_lot(sign, date, row.quantity.value())
        except ValueError as e:
            self.practice.warn(str(e))
            return
        self._done()

    def _all(self, sign: int) -> None:
        self.practice.close_all(sign)
        self._done()

    def _done(self) -> None:
        self.open("")
        self.practice.window.chart.setFocus()

    def fit(self) -> None:
        # 表示前の部品は大きさに数えられないので、先に表示してから測る
        for i in range(self.area.count()):
            self.area.itemAt(i).widget().show()
        self.held.setFixedHeight(0)  # ほかの部品の高さを先に決め、残りを建玉に使う
        self.layout().invalidate()
        self.layout().activate()
        hint = self.layout().totalSizeHint()
        margins = self.layout().contentsMargins()
        self.held.fit(hint.width() - margins.left() - margins.right() - 4, self.parentWidget().height() - hint.height())
        self.layout().invalidate()
        self.layout().activate()
        self.adjustSize()
        self.resized.emit()
