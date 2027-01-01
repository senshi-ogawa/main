"""練習中にチャートの上に出る、大きな操作ボタンの箱。上の帯をドラッグして動かせる。"""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

# (名前, 表示, 色)
BUTTONS = (("next", "1日進める ▶", "#2c8a4b"), ("back", "◀ 1日戻る", "#6b7280"),
           ("buy", "買う", "#d6303a"), ("sell", "売る", "#1f6fc4"))


class ActionBox(QtWidgets.QFrame):
    moved = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("actions")
        self.setStyleSheet("#actions { background: white; border: 2px solid #555; border-radius: 10px; }")
        self._grab = None
        title = QtWidgets.QLabel("⠿ 練習の操作（ここをドラッグで移動）")
        title.setStyleSheet("color:#555; font-size:12px;")
        title.setCursor(QtCore.Qt.CursorShape.SizeAllCursor)
        title.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.order = QtWidgets.QLabel()
        self.order.setStyleSheet("color:black; font-size:14px; font-weight:bold;")
        self.order.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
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
        self.cancel = QtWidgets.QPushButton("注文を取り消す")
        self.cancel.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.cancel.setAutoDefault(False)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 10)
        layout.addWidget(title)
        layout.addLayout(grid)
        layout.addWidget(self.order)
        layout.addWidget(self.cancel)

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
        self._grab = None
        self.moved.emit()
        ev.accept()
