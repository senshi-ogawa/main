"""練習中にチャートの上に出る、大きな操作ボタンの箱。上の帯をドラッグして動かせる。

「買う」「売る」を押すと、箱の下の方に続きの選択肢や株数の欄が出る。
選んだ内容は注文になり、「1日進める」で次の日の始値で約定する。
"""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

# (名前, 表示, 色)。並びは左上から右へ
BUTTONS = (("back", "◀ 1日戻る", "#6b7280"), ("next", "1日進める ▶", "#2c8a4b"),
           ("buy", "買う", "#d6303a"), ("sell", "売る", "#1f6fc4"))
HOVER = "#dbeafe"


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


class ActionBox(QtWidgets.QFrame):
    moved = QtCore.Signal()
    resized = QtCore.Signal()  # 中身が変わって大きさが変わった

    def __init__(self, parent: QtWidgets.QWidget, practice) -> None:
        super().__init__(parent)
        self.practice = practice
        self.setObjectName("actions")
        self.setStyleSheet("#actions { background: white; border: 2px solid #555; border-radius: 10px; }")
        self._grab = None
        title = QtWidgets.QLabel("⠿ 練習の操作（ここをドラッグで移動）")
        title.setStyleSheet("color:#555; font-size:12px;")
        title.setCursor(QtCore.Qt.CursorShape.SizeAllCursor)
        title.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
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
        layout.addWidget(title)
        layout.addLayout(grid)
        layout.addLayout(self.area)
        layout.addWidget(self.order)
        layout.addWidget(self.cancel)
        layout.addWidget(self.finish)
        self.page = ""
        self.choices: dict = {}
        self.rows: list = []
        self.quantity = None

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
        self._fit()

    def _clear(self) -> None:
        while self.area.count():
            widget = self.area.takeAt(0).widget()
            if widget:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()
        self.choices, self.rows, self.quantity = {}, [], None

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
        self._fit()
        self.quantity.setFocus()
        self.quantity.selectAll()

    def _confirm(self, side: int, mode: str) -> None:
        self.quantity.interpretText()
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
        price, rate = practice.latest_price()
        fx = practice.session.fx
        inner = QtWidgets.QWidget()
        inner.setStyleSheet("background:white;")
        column = QtWidgets.QVBoxLayout(inner)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        verb = "売る" if sign > 0 else "買い戻す"
        for date, qty, cost, cost_rate in practice.holdings(sign):
            gain = sign * qty * ((price - cost) * rate if fx else price * rate - cost * cost_rate)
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
        self._fit()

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

    def _fit(self) -> None:
        # 表示前の部品は大きさに数えられないので、先に表示してから測る
        for i in range(self.area.count()):
            self.area.itemAt(i).widget().show()
        self.layout().invalidate()
        self.layout().activate()
        self.adjustSize()
        self.resized.emit()

    # --- 移動 ---

    def place(self, x: int, y: int) -> None:
        """親の中に収まる位置へ置く。"""
        room = self.parentWidget()
        x = max(0, min(x, room.width() - self.width()))
        y = max(0, min(y, room.height() - self.height()))
        self.move(x, y)

    def mousePressEvent(self, ev) -> None:
        self._grab = ev.position().toPoint()
        ev.accept()

    def mouseMoveEvent(self, ev) -> None:
        if self._grab is not None:
            p = self.pos() + ev.position().toPoint() - self._grab
            self.place(p.x(), p.y())
        ev.accept()

    def mouseReleaseEvent(self, ev) -> None:
        if self._grab is not None:
            self._grab = None
            self.moved.emit()
        ev.accept()
