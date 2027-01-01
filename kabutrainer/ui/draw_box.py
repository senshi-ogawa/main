"""「描画」タブを開いている間だけチャートの上に出る、描画の道具の箱。"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from .. import drawings as dr
from .floating_box import FloatingBox

ICON = 28


def tool_icon(tool: str) -> QtGui.QIcon:
    """道具の形を表す小さな絵。"""
    pix = QtGui.QPixmap(ICON * 2, ICON * 2)
    pix.setDevicePixelRatio(2)
    pix.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pix)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    p.setPen(QtGui.QPen(QtGui.QColor("#222222"), 2.2))
    if tool == dr.LINE:
        p.drawLine(5, 22, 23, 6)
    elif tool == dr.HLINE:
        p.drawLine(3, 14, 25, 14)
    elif tool == dr.RECT:
        p.drawRect(5, 7, 18, 14)
    else:  # 選択の矢印
        p.setBrush(QtGui.QColor("#222222"))
        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(*q) for q in
                                       ((8, 4), (8, 22), (13, 17.5), (20, 17))]))
    p.end()
    return QtGui.QIcon(pix)


class DrawBox(FloatingBox):
    tool_chosen = QtCore.Signal(str)

    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent, "drawing", "描画")
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(6)
        self.tools = {}
        for n, (tool, text) in enumerate({"": "選択", **dr.KINDS}.items()):
            button = self._button(text)
            button.setCheckable(True)
            button.setIcon(tool_icon(tool))
            button.clicked.connect(lambda _=False, t=tool: self.tool_chosen.emit(t))
            grid.addWidget(button, n // 2, n % 2)
            self.tools[tool] = button
        self.color, self.width_button = self._button("色"), self._button("太さ")
        self.delete, self.clear = self._button("削除"), self._button("全消去")
        for n, button in enumerate((self.color, self.width_button, self.delete, self.clear)):
            grid.addWidget(button, 2 + n // 2, n % 2)
        self.finish = self._button("描画を終える")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 10)
        layout.addWidget(self.title)
        layout.addLayout(grid)
        layout.addWidget(self.finish)

    @staticmethod
    def _button(text: str) -> QtWidgets.QPushButton:
        b = QtWidgets.QPushButton(text)
        b.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        b.setAutoDefault(False)
        b.setMinimumSize(104, 38)
        b.setIconSize(QtCore.QSize(ICON, ICON))
        b.setStyleSheet(
            "QPushButton { background:white; color:black; border:2px solid #999; border-radius:8px;"
            "font-size:14px; font-weight:bold; padding:2px 6px; }"
            "QPushButton:hover { background:#dbeafe; border-color:#1f6fc4; }"
            "QPushButton:checked { background:#bcd7fb; border-color:#1f6fc4; }"
            "QPushButton::menu-indicator { width:0; }")
        return b

    def show_tool(self, tool: str) -> None:
        for key, button in self.tools.items():
            button.setChecked(key == tool)

    def show_style(self, icon: QtGui.QIcon, width: float) -> None:
        self.color.setIcon(icon)
        self.width_button.setText(f"太さ {width:.0f}")
