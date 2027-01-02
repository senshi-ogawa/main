"""入力欄のそばに出す、注意の吹き出し。操作の邪魔をせず、直すと消える。"""
from __future__ import annotations

from typing import Optional

from PySide6 import QtCore, QtWidgets
from . import fonts


class Balloon(QtWidgets.QLabel):
    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("balloon")
        fonts.style(self, "#balloon { background:#fff3f3; color:#222; border:3px solid #d6303a;"
                           "border-radius:10px; padding:8px 12px; font-size:14px; }")
        self.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.anchor: Optional[QtWidgets.QWidget] = None
        self.beside: Optional[QtWidgets.QWidget] = None
        self.timer = QtCore.QTimer(self)
        self.timer.setSingleShot(True)
        self.timer.timeout.connect(self.dismiss)
        self.hide()

    def point(self, anchor: QtWidgets.QWidget, beside: QtWidgets.QWidget, title: str, text: str,
              seconds: int = 0) -> None:
        """anchor の高さで beside の右に出す。入らなければ anchor の上。seconds が 0 なら出したままにする。"""
        host = anchor.window()
        if self.parentWidget() is not host:
            if self.parentWidget() is not None:
                self.parentWidget().removeEventFilter(self)
            self.setParent(host)
            host.installEventFilter(self)
        self.anchor, self.beside = anchor, beside
        self.setText(fonts.sized(f"<span style='color:#d6303a; font-size:20px; font-weight:800;'>{title}</span><br>{text}"))
        self.adjustSize()
        self.follow()
        self.show()
        self.raise_()
        self.timer.stop()
        if seconds:
            self.timer.start(seconds * 1000)

    def dismiss(self) -> None:
        self.timer.stop()
        self.anchor = self.beside = None
        self.hide()

    def follow(self) -> None:
        """指している欄が動いたら、ついて行く。"""
        if self.anchor is None:
            return
        host, zero = self.parentWidget(), QtCore.QPoint(0, 0)
        spot, side = self.anchor.mapTo(host, zero), self.beside.mapTo(host, zero)
        x, y = side.x() + self.beside.width() + 8, spot.y()
        if x + self.width() > host.width():
            x, y = spot.x(), spot.y() - self.height() - 8
        self.move(max(0, min(x, host.width() - self.width())), max(0, min(y, host.height() - self.height())))

    def eventFilter(self, watched, event) -> bool:
        if event.type() == QtCore.QEvent.Type.Resize:
            QtCore.QTimer.singleShot(0, self, self.follow)  # 中の部品が並び終わってから
        return False
