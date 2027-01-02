"""チャートの上に浮かび、ドラッグで動かせる箱。"""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets
from . import fonts


class FloatingBox(QtWidgets.QFrame):
    moved = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget, name: str, title: str) -> None:
        super().__init__(parent)
        self.setObjectName(name)
        self.setStyleSheet(f"#{name} {{ background: white; border: 2px solid #555; border-radius: 10px; }}")
        self.setCursor(QtCore.Qt.CursorShape.ArrowCursor)  # 下のチャートの十字を引き継がない
        self._grab = None
        self.title = QtWidgets.QLabel(f"⠿ {title}（ここをドラッグで移動）")
        fonts.style(self.title, "color:#555; font-size:12px;")
        self.title.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)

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
