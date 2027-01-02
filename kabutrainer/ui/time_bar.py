"""チャートの期間を左右に動かすスクロールバー。"""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from .chart import AXIS_WIDTH, ChartView

SCALE = 20  # 足1本を何目盛りにするか。足の途中の位置でも滑らかに動くようにする
STYLE = f"""
QScrollBar:horizontal {{ background:#ececec; height:16px; margin:0 {AXIS_WIDTH}px 0 0; border-radius:8px; }}
QScrollBar::handle:horizontal {{ background:#9a9a9a; min-width:40px; margin:2px; border-radius:6px; }}
QScrollBar::handle:horizontal:hover, QScrollBar::handle:horizontal:pressed {{ background:#6f6f6f; }}
QScrollBar::handle:horizontal:disabled {{ background:#dcdcdc; }}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal {{ width:0; }}
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{ background:none; }}
"""


class TimeBar(QtWidgets.QScrollBar):
    def __init__(self, chart: ChartView) -> None:
        super().__init__(QtCore.Qt.Orientation.Horizontal)
        self.chart = chart
        self._moving = False
        self.setStyleSheet(STYLE)  # OS の細いバーは、使わない間に消えることがある
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)  # 矢印キーは練習の操作に使う
        self.setToolTip("ドラッグすると、チャートの期間を左右に動かせます")
        self.valueChanged.connect(self._move)
        chart.time_moved.connect(self.follow)
        self.follow()

    def follow(self) -> None:
        """チャートの表示範囲に合わせる。"""
        if self._moving:
            return
        with QtCore.QSignalBlocker(self):
            if not self.chart.data:
                self.setRange(0, 0)
                self.setEnabled(False)
                return
            left, right = self.chart.time_limits()
            x0, x1 = self.chart.price.viewRange()[0]
            self.setRange(0, max(0, round((right - left - (x1 - x0)) * SCALE)))
            self.setPageStep(max(1, round((x1 - x0) * SCALE)))
            self.setSingleStep(SCALE)
            self.setValue(round((x0 - left) * SCALE))
            self.setEnabled(self.maximum() > 0)

    def _move(self, value: int) -> None:
        if not self.chart.data:
            return
        x0, x1 = self.chart.price.viewRange()[0]
        left = self.chart.time_limits()[0] + value / SCALE
        self._moving = True
        try:
            self.chart.price.setXRange(left, left + x1 - x0, padding=0)
        finally:
            self._moving = False
