"""ローソク足・移動平均線・出来高のチャート。

ホイールで拡大縮小、ドラッグかトラックパッドの横スワイプで期間を移動する。縦軸は見えている範囲に自動で合わせる。
"""
from __future__ import annotations

from typing import List, Optional

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from ..chart_data import (MA_PERIODS, ChartData, date_ticks, format_price, moving_average,
                          value_range)

CANDLE_LINE = "#000000"  # 足の枠とひげ
RISING_FILL = "#ffffff"  # 陽線は白抜き
FALLING_FILL = "#000000"  # 陰線は黒塗り
VOLUME_COLOR = "#9a9a9a"
UP = "#d6303a"      # 前日比の文字（上げ）
DOWN = "#1f6fc4"    # 前日比の文字（下げ）
MA_COLORS = ("#e08a00", "#2c9a57", "#8a4fc0")
INITIAL_BARS = 120
MIN_BARS = 15
RIGHT_SPACE = 3     # 最新の足の右に空ける本数
AXIS_WIDTH = 76
BODY = 0.35         # 足の幅の半分


class DateAxis(pg.AxisItem):
    def __init__(self) -> None:
        super().__init__(orientation="bottom")
        self.data: Optional[ChartData] = None

    def set_data(self, data: Optional[ChartData]) -> None:
        self.data = data
        self.picture = None
        self.update()

    def tickValues(self, minVal, maxVal, size):
        if not self.data:
            return []
        start, stop = self.data.clip(minVal, maxVal)
        self._labels = dict(date_ticks(self.data.dates, start, stop, max(2, int(size // 75))))
        return [(1, list(self._labels))]

    def tickStrings(self, values, scale, spacing):
        return [self._labels.get(int(v), "") for v in values]


class PriceAxis(pg.AxisItem):
    def __init__(self) -> None:
        super().__init__(orientation="right")
        self.enableAutoSIPrefix(False)
        self.setWidth(AXIS_WIDTH)

    def tickStrings(self, values, scale, spacing):
        decimals = max(0, int(np.ceil(-np.log10(spacing)))) if spacing > 0 else 0
        return [format_price(v, decimals) for v in values]


class VolumeAxis(PriceAxis):
    def tickStrings(self, values, scale, spacing):
        return ["0" if v == 0 else f"{v / 1e4:,.10g}万" if spacing >= 1e3 else f"{v:,.0f}"
                for v in values]


class TimeViewBox(pg.ViewBox):
    """縦の動きで拡大縮小、トラックパッドの横の動きで期間を移動する。"""

    def wheelEvent(self, ev, axis=None) -> None:
        if ev.orientation() == QtCore.Qt.Orientation.Horizontal:
            x0, x1 = self.viewRange()[0]
            self.translateBy(x=-ev.delta() / 1200 * (x1 - x0))
            ev.accept()
        else:
            super().wheelEvent(ev, axis)


class BarsItem(pg.GraphicsObject):
    """見えている足だけを描く。"""

    def __init__(self, kind: str) -> None:
        super().__init__()
        self.kind = kind  # candle / volume
        self.data: Optional[ChartData] = None
        self._rect = QtCore.QRectF()

    def set_data(self, data: Optional[ChartData]) -> None:
        self.prepareGeometryChange()
        self.data = data
        if data:
            lo = float(data.low.min()) if self.kind == "candle" else 0.0
            hi = float((data.high if self.kind == "candle" else data.volume).max())
            self._rect = QtCore.QRectF(-0.5, lo, len(data), max(hi - lo, 1e-9))
        else:
            self._rect = QtCore.QRectF()
        self.update()

    def boundingRect(self) -> QtCore.QRectF:
        return self._rect

    def paint(self, painter, option, widget=None) -> None:
        view = self.getViewBox()
        if not self.data or view is None:
            return
        d = self.data
        start, stop = d.clip(*view.viewRange()[0])
        rising = d.close >= d.open
        for fill, wanted in ((RISING_FILL, True), (FALLING_FILL, False)):
            lines: List[QtCore.QLineF] = []
            rects: List[QtCore.QRectF] = []
            for i in np.flatnonzero(rising[start:stop] == wanted) + start:
                x = float(i)
                if self.kind == "volume":
                    rects.append(QtCore.QRectF(x - BODY, 0.0, 2 * BODY, float(d.volume[i])))
                    continue
                o, c = float(d.open[i]), float(d.close[i])
                lines.append(QtCore.QLineF(x, float(d.low[i]), x, float(d.high[i])))
                if o == c:  # 高さのない四角は見えないので横線にする
                    lines.append(QtCore.QLineF(x - BODY, c, x + BODY, c))
                else:
                    rects.append(QtCore.QRectF(x - BODY, min(o, c), 2 * BODY, abs(c - o)))
            volume = self.kind == "volume"
            painter.setPen(pg.mkPen(VOLUME_COLOR if volume else CANDLE_LINE))
            painter.setBrush(pg.mkBrush(VOLUME_COLOR if volume else fill))
            if lines:
                painter.drawLines(lines)
            if rects:
                painter.drawRects(rects)


class ChartView(QtWidgets.QWidget):
    def __init__(self, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self.data: Optional[ChartData] = None
        self.decimals = 1
        self.averages: List[np.ndarray] = []

        self.info = QtWidgets.QLabel()
        self.info.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.graphics = pg.GraphicsLayoutWidget()
        self.graphics.setBackground("w")
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.info)
        layout.addWidget(self.graphics, 1)

        # 出来高がない銘柄では出来高の欄ごと外すので、日付の軸は両方に持たせて片方だけ出す
        self.date_axes = (DateAxis(), DateAxis())
        self.price = self._add_plot(0, {"right": PriceAxis(), "bottom": self.date_axes[0]})
        self.volume = self._add_plot(1, {"right": VolumeAxis(), "bottom": self.date_axes[1]})
        self.price.hideAxis("bottom")
        self.has_volume = True
        self.volume.setXLink(self.price)
        self.graphics.ci.layout.setRowStretchFactor(0, 4)
        self.graphics.ci.layout.setRowStretchFactor(1, 1)

        self.candles = BarsItem("candle")
        self.price.addItem(self.candles)
        self.volume_bars = BarsItem("volume")
        self.volume.addItem(self.volume_bars)
        self.ma_lines = [self.price.plot(pen=pg.mkPen(c, width=1.5), connect="finite")
                         for c in MA_COLORS]

        pen = pg.mkPen("#888888", style=QtCore.Qt.PenStyle.DashLine)
        self.cursors = []
        for plot in (self.price, self.volume):
            line = pg.InfiniteLine(angle=90, movable=False, pen=pen)
            line.hide()
            plot.addItem(line, ignoreBounds=True)
            self.cursors.append(line)

        self.price.getViewBox().sigXRangeChanged.connect(self._fit_y)
        self.graphics.scene().sigMouseMoved.connect(self._mouse_moved)

    def _add_plot(self, row: int, axes: dict) -> pg.PlotItem:
        plot = self.graphics.addPlot(row=row, col=0, axisItems=axes, viewBox=TimeViewBox())
        plot.hideAxis("left")
        plot.showAxis("right")
        plot.showGrid(x=False, y=True, alpha=0.15)
        plot.hideButtons()
        plot.setMenuEnabled(False)
        plot.setMouseEnabled(x=True, y=False)
        plot.disableAutoRange()
        for axis in axes.values():
            axis.setPen("#999999")
            axis.setTextPen("#444444")
        return plot

    def _show_volume(self, show: bool) -> None:
        if show == self.has_volume:
            return
        self.has_volume = show
        if show:
            self.graphics.addItem(self.volume, row=1, col=0)
        else:
            self.graphics.removeItem(self.volume)
        self.price.showAxis("bottom", not show)

    def set_data(self, data: Optional[ChartData], decimals: int = 1) -> None:
        self.data = data if data else None
        self.decimals = decimals
        self.averages = [moving_average(data.close, n) for n in MA_PERIODS] if self.data else []
        for axis in self.date_axes:
            axis.set_data(self.data)
        self.candles.set_data(self.data)
        self.volume_bars.set_data(self.data)
        for i, line in enumerate(self.ma_lines):
            if self.data:
                line.setData(np.arange(len(data)), self.averages[i])
            else:
                line.setData([], [])
        for c in self.cursors:
            c.hide()
        if not self.data:
            self.info.setText("<br>")
            return
        n = len(data)
        self._show_volume(bool(data.volume.any()))  # 為替には出来高がない
        right = n - 0.5 + RIGHT_SPACE
        left = min(-0.5, right - MIN_BARS)
        for plot in (self.price, self.volume):
            plot.setLimits(xMin=left, xMax=right, minXRange=MIN_BARS, maxXRange=right - left)
        self.price.setXRange(max(left, right - INITIAL_BARS), right, padding=0)
        self._fit_y()
        self._show_info(n - 1)

    def _fit_y(self, *_args) -> None:
        if not self.data:
            return
        start, stop = self.data.clip(*self.price.viewRange()[0])
        r = value_range([self.data.low, self.data.high, *self.averages], start, stop)
        if r:
            self.price.setYRange(*r, padding=0)
        top = self.data.volume[start:stop].max() if stop > start else 0
        self.volume.setYRange(0, float(top) * 1.1 or 1.0, padding=0)

    def _mouse_moved(self, pos: QtCore.QPointF) -> None:
        if not self.data:
            return
        box = self.price.getViewBox()
        inside = any(p.scene() is not None and p.sceneBoundingRect().contains(pos)
                     for p in (self.price, self.volume))
        i = int(round(box.mapSceneToView(pos).x())) if inside else -1
        hit = 0 <= i < len(self.data)
        for c in self.cursors:
            c.setVisible(hit)
            if hit:
                c.setPos(i)
        self._show_info(i if hit else len(self.data) - 1)

    def _show_info(self, i: int) -> None:
        d = self.data
        assert d is not None

        def price(v: float) -> str:
            return format_price(v, self.decimals)

        parts = [f"<b>{d.dates[i]:%Y/%m/%d}</b>（{'月火水木金土日'[d.dates[i].weekday()]}）",
                 f"始 {price(d.open[i])}", f"高 {price(d.high[i])}",
                 f"安 {price(d.low[i])}", f"終 <b>{price(d.close[i])}</b>"]
        if i and d.close[i - 1]:
            diff = d.close[i] - d.close[i - 1]
            color = UP if diff > 0 else DOWN if diff < 0 else "#888888"
            parts.append(f"<span style='color:{color}'>前日比 {diff:+,.{self.decimals}f}"
                         f"（{diff / d.close[i - 1]:+.2%}）</span>")
        if d.volume.any():
            parts.append(f"出来高 {d.volume[i]:,.0f}")
        averages = []
        for n, color, ma in zip(MA_PERIODS, MA_COLORS, self.averages):
            value = price(ma[i]) if np.isfinite(ma[i]) else "-"
            averages.append(f"<span style='color:{color}'>{n}日線 {value}</span>")
        # 行数が変わるとチャートの高さが動いてしまうので、いつも2行にする
        gap = "&nbsp;&nbsp; "
        self.info.setText(gap.join(parts) + "<br>" + gap.join(averages))
