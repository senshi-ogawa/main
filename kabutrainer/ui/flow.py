"""幅に合わせて折り返す並べ方。リボンと情報バーを画面のどの辺に置いても中身が見えるようにする。"""
from __future__ import annotations

from typing import List, Optional

from PySide6 import QtCore, QtWidgets


class FlowLayout(QtWidgets.QLayout):
    def __init__(self, parent: Optional[QtWidgets.QWidget] = None, gap: int = 6) -> None:
        super().__init__(parent)
        self._items: List[QtWidgets.QLayoutItem] = []
        self.gap = gap
        self.right_from: Optional[int] = None  # 1行に収まるとき、この番号から右へ寄せる

    def addItem(self, item) -> None:
        self._items.append(item)

    def count(self) -> int:
        return len(self._items)

    def itemAt(self, i: int):
        return self._items[i] if 0 <= i < len(self._items) else None

    def takeAt(self, i: int):
        return self._items.pop(i) if 0 <= i < len(self._items) else None

    def expandingDirections(self):
        return QtCore.Qt.Orientation(0)

    def hasHeightForWidth(self) -> bool:
        return True

    def heightForWidth(self, width: int) -> int:
        return self._place(QtCore.QRect(0, 0, width, 0), False)

    def setGeometry(self, rect: QtCore.QRect) -> None:
        super().setGeometry(rect)
        self._place(rect, True)

    def sizeHint(self) -> QtCore.QSize:
        m = self.contentsMargins()
        sizes = [i.sizeHint() for i in self._items if not i.isEmpty()]
        width = sum(s.width() for s in sizes) + self.gap * max(0, len(sizes) - 1)
        height = max((s.height() for s in sizes), default=0)
        return QtCore.QSize(width + m.left() + m.right(), height + m.top() + m.bottom())

    def minimumSize(self) -> QtCore.QSize:
        return QtCore.QSize(150, self.sizeHint().height())

    def _place(self, rect: QtCore.QRect, move: bool) -> int:
        m = self.contentsMargins()
        area = rect.adjusted(m.left(), m.top(), -m.right(), -m.bottom())
        rows, width = [[]], 0
        for n, item in enumerate(self._items):
            if item.isEmpty():
                continue
            size = item.sizeHint()
            w = min(size.width(), max(1, area.width()))
            if rows[-1] and width + self.gap + w > area.width():
                last = rows[-1][-1]
                heading = len(rows[-1]) > 1 and last[1].widget() and last[1].widget().property("heading")
                rows.append([rows[-1].pop()] if heading else [])  # 見出しだけを行の終わりに残さない
                width = last[2] if heading else 0
            width += w + (self.gap if rows[-1] else 0)
            rows[-1].append((n, item, w, size.height()))
        y = area.y()
        for row in rows:
            height = max((h for *_, h in row), default=0)
            x = area.x()
            spare = area.width() - sum(w for _, _, w, _ in row) - self.gap * (len(row) - 1)
            for n, item, w, h in row:
                if len(rows) == 1 and n == self.right_from:
                    x += max(0, spare)
                if move:
                    item.setGeometry(QtCore.QRect(x, y + (height - h) // 2, w, h))
                x += w + self.gap
            y += height + self.gap
        return y - self.gap - rect.y() + m.bottom()


class FlowBox(QtWidgets.QWidget):
    """折り返した行数に合わせて、必要な高さを確保する。"""

    def __init__(self, gap: int = 6) -> None:
        super().__init__()
        self.flow = FlowLayout(self, gap)
        self.flow.setContentsMargins(6, 3, 6, 3)

    def fit(self, width: int) -> None:
        self.setMinimumHeight(self.flow.heightForWidth(width))

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        self.fit(self.width())


class Grip(QtWidgets.QLabel):
    """ボックスを引き出すためのつまみ。題名の帯の代わりに左端に置く。"""

    def __init__(self, name: str) -> None:
        super().__init__("⋮⋮")
        self.setFixedWidth(16)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.setToolTip(f"{name}：ドラッグで移動、ダブルクリックで切り離し・元に戻す")
        self.setCursor(QtCore.Qt.CursorShape.SizeAllCursor)
        self.setStyleSheet("background:#e4e4e4; color:#666;")

    def mousePressEvent(self, ev) -> None:
        ev.ignore()  # 移動は QDockWidget に任せる

    mouseMoveEvent = mouseReleaseEvent = mouseDoubleClickEvent = mousePressEvent


class BarDock(QtWidgets.QDockWidget):
    """情報バーとリボンのボックス。動かせるが閉じられない。"""

    def __init__(self, title: str, name: str, body: QtWidgets.QWidget, parent) -> None:
        super().__init__(title, parent)
        self.setObjectName(name)
        feature = QtWidgets.QDockWidget.DockWidgetFeature
        self.setFeatures(feature.DockWidgetMovable | feature.DockWidgetFloatable
                         | feature.DockWidgetVerticalTitleBar)
        self.setTitleBarWidget(Grip(title))
        self.setWidget(body)

    def closeEvent(self, ev) -> None:
        ev.ignore()
