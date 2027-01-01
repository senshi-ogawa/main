"""ローソク足と指標のチャート。

ホイールで拡大縮小、トラックパッドの横スワイプか Shift + ドラッグで期間を移動する。
左ドラッグは期間の選択 (網がけと本数の表示)、右クリックはメニュー。
クリックした日には縦の線が残る。同じ日をもう一度クリックすると消える。
描画の道具を選んでいる間の左ドラッグは図形を描き、選んだ図形の上では図形を動かす。
縦軸は見えている範囲に自動で合わせる。右の価格の目盛りをドラッグかホイールすると手動になる。
サブ枠 (出来高・RSI など) は横軸を共有し、境界をドラッグして高さを変えられる。
"""
from __future__ import annotations

import bisect
import datetime as dt
from typing import List, Optional

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from .. import drawings as dr
from .. import indicators as ind
from ..chart_data import ChartData, date_ticks, format_price, period_bars, value_range

CANDLE_LINE = "#000000"  # 足の枠とひげ
RISING_FILL = "#ffffff"  # 陽線は白抜き
FALLING_FILL = "#000000"  # 陰線は黒塗り
UP = "#d6303a"           # 前日比の文字（上げ）
DOWN = "#1f6fc4"         # 前日比の文字（下げ）
INITIAL_BARS = 120
MIN_BARS = 15            # ホイールで拡大できる下限
RIGHT_SPACE = 3          # 最新の足の右に空ける本数
SELECTION_COLOR = "#f2c14e"
SELECTION_ALPHA = 55
HINT_COLOR = "#b000c8"
PIN_COLOR = "#333333"     # クリックした日に残る縦の線
GRAB = 7                 # 図形の線からこの画素数以内なら選べる
AXIS_WIDTH = 76
BODY = 0.35              # 足の幅の半分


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


class ValueAxis(pg.AxisItem):
    zoomed = QtCore.Signal(float)  # 縦軸の上で拡大縮小した (倍率)

    def __init__(self, big: bool = False) -> None:
        super().__init__(orientation="right")
        self.big = big
        self.enableAutoSIPrefix(False)
        self.setWidth(AXIS_WIDTH)

    def tickStrings(self, values, scale, spacing):
        if self.big and spacing >= 1e3:
            return ["0" if v == 0 else f"{v / 1e4:,.10g}万" for v in values]
        decimals = max(0, int(np.ceil(-np.log10(spacing)))) if spacing > 0 else 0
        return [format_price(v, decimals) for v in values]

    def wheelEvent(self, ev) -> None:
        self.zoomed.emit(1.0015 ** -ev.delta())
        ev.accept()

    def mouseDragEvent(self, ev) -> None:
        dy = ev.pos().y() - ev.lastPos().y()
        self.zoomed.emit(1.01 ** dy)
        ev.accept()


class TimeViewBox(pg.ViewBox):
    """縦の動きで拡大縮小、トラックパッドの横の動きで期間を移動する。"""

    swept = QtCore.Signal(object, object, bool, bool)  # 左ドラッグ (始点, 今の点, 始めか, 終わりか)
    clicked = QtCore.Signal(object)              # 左クリックした点
    menu_asked = QtCore.Signal(float, object)    # 右クリック (x, 画面上の位置)

    def mouseDragEvent(self, ev, axis=None) -> None:
        shift = ev.modifiers() & QtCore.Qt.KeyboardModifier.ShiftModifier
        if axis is None and ev.button() == QtCore.Qt.MouseButton.LeftButton and not shift:
            ev.accept()  # チャートは動かさず、範囲だけ選ぶ
            self.swept.emit(self.mapToView(ev.buttonDownPos()), self.mapToView(ev.pos()),
                            ev.isStart(), ev.isFinish())
        else:
            super().mouseDragEvent(ev, axis)

    def mouseClickEvent(self, ev) -> None:
        if ev.button() == QtCore.Qt.MouseButton.RightButton:
            ev.accept()
            pos = ev.screenPos()
            self.menu_asked.emit(self.mapToView(ev.pos()).x(), QtCore.QPoint(int(pos.x()), int(pos.y())))
        elif ev.button() == QtCore.Qt.MouseButton.LeftButton:
            ev.accept()
            if not ev.double():  # 2回目も数えると、残した線がすぐ消えてしまう
                self.clicked.emit(self.mapToView(ev.pos()))

    def wheelEvent(self, ev, axis=None) -> None:
        if ev.orientation() == QtCore.Qt.Orientation.Horizontal:
            x0, x1 = self.viewRange()[0]
            self.translateBy(x=-ev.delta() / 1200 * (x1 - x0))
            ev.accept()
        else:
            super().wheelEvent(ev, axis)


class CandleItem(pg.GraphicsObject):
    """見えている足だけを描く。"""

    def __init__(self, data: ChartData) -> None:
        super().__init__()
        self.data = data
        lo, hi = float(data.low.min()), float(data.high.max())
        self._rect = QtCore.QRectF(-0.5, lo, len(data), max(hi - lo, 1e-9))

    def boundingRect(self) -> QtCore.QRectF:
        return self._rect

    def paint(self, painter, option, widget=None) -> None:
        view = self.getViewBox()
        if view is None:
            return
        d = self.data
        start, stop = d.clip(*view.viewRange()[0])
        rising = d.close >= d.open
        for fill, wanted in ((RISING_FILL, True), (FALLING_FILL, False)):
            lines: List[QtCore.QLineF] = []
            rects: List[QtCore.QRectF] = []
            for i in np.flatnonzero(rising[start:stop] == wanted) + start:
                x = float(i)
                o, c = float(d.open[i]), float(d.close[i])
                top, bottom = max(o, c), min(o, c)
                lines.append(QtCore.QLineF(x, float(d.low[i]), x, bottom))
                lines.append(QtCore.QLineF(x, top, x, float(d.high[i])))
                if o == c:  # 高さのない四角は見えないので横線にする
                    lines.append(QtCore.QLineF(x - BODY, c, x + BODY, c))
                else:
                    rects.append(QtCore.QRectF(x - BODY, bottom, 2 * BODY, top - bottom))
            painter.setPen(pg.mkPen(CANDLE_LINE))
            painter.setBrush(pg.mkBrush(fill))
            if lines:
                painter.drawLines(lines)
            if rects:
                painter.drawRects(rects)


class HistItem(pg.GraphicsObject):
    """0 から伸びる棒 (出来高、MACD の差)。"""

    def __init__(self, values: np.ndarray, color: str) -> None:
        super().__init__()
        self.values = values
        self.color = color
        finite = values[np.isfinite(values)]
        lo = min(0.0, float(finite.min())) if len(finite) else 0.0
        hi = max(0.0, float(finite.max())) if len(finite) else 1.0
        self._rect = QtCore.QRectF(-0.5, lo, len(values), max(hi - lo, 1e-9))

    def boundingRect(self) -> QtCore.QRectF:
        return self._rect

    def paint(self, painter, option, widget=None) -> None:
        view = self.getViewBox()
        if view is None:
            return
        x0, x1 = view.viewRange()[0]
        start = max(0, int(np.floor(x0 + 0.5)))
        stop = min(len(self.values), int(np.ceil(x1 - 0.5)) + 1)
        rects = [QtCore.QRectF(i - BODY, 0.0, 2 * BODY, float(self.values[i]))
                 for i in range(start, stop) if np.isfinite(self.values[i])]
        if rects:
            painter.setPen(pg.mkPen(self.color))
            painter.setBrush(pg.mkBrush(self.color))
            painter.drawRects(rects)


class Pane:
    """チャート本体かサブ枠の1つ。"""

    def __init__(self, indicator: Optional[ind.Indicator]) -> None:
        self.indicator = indicator  # None ならチャート本体
        self.date_axis = DateAxis()
        volume = indicator is not None and indicator.key == "volume"
        self.value_axis = ValueAxis(big=volume)
        self.widget = pg.PlotWidget(
            viewBox=TimeViewBox(), background="w",
            axisItems={"right": self.value_axis, "bottom": self.date_axis})
        self.plot = self.widget.getPlotItem()
        self.plot.hideAxis("left")
        self.plot.showAxis("right")
        self.plot.showGrid(x=False, y=True, alpha=0.15)
        self.plot.hideButtons()
        self.plot.setMenuEnabled(False)
        self.plot.setMouseEnabled(x=True, y=False)
        self.plot.disableAutoRange()
        for axis in (self.value_axis, self.date_axis):
            axis.setPen("#999999")
            axis.setTextPen("#444444")
        self.cursor = pg.InfiniteLine(
            angle=90, movable=False, pen=pg.mkPen("#888888", style=QtCore.Qt.PenStyle.DashLine))
        self.cursor.hide()
        self.plot.addItem(self.cursor, ignoreBounds=True)
        self.pin = pg.InfiniteLine(angle=90, movable=False, pen=pg.mkPen(PIN_COLOR, width=1.5))
        self.pin.hide()
        self.plot.addItem(self.pin, ignoreBounds=True)
        self.region = pg.LinearRegionItem(movable=False, pen=pg.mkPen(None))
        self.region.setZValue(-20)
        self.region.hide()
        self.plot.addItem(self.region, ignoreBounds=True)
        self.series: List[np.ndarray] = []
        self.label = pg.TextItem(anchor=(0, 0))
        self.label.setParentItem(self.plot.getViewBox())
        self.label.setPos(4, 0)


class ChartView(QtWidgets.QWidget):
    menu_asked = QtCore.Signal(int, object)  # 右クリックした足の番号, 画面上の位置
    shapes_changed = QtCore.Signal()         # 図形を描いた・動かした・消した
    tool_changed = QtCore.Signal(str)        # 描画の道具 ("" は選択)

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self.data: Optional[ChartData] = None
        self.decimals = 1
        self.indicators: List[ind.Indicator] = ind.defaults()
        self.values: List[list] = []  # indicators と同じ順の計算結果
        self.panes: List[Pane] = []
        self.auto_y = True
        self._syncing = False
        self.marks: list = []
        self.memos: list = []
        self.memo_mode = "全文"
        self.selection: Optional[tuple] = None  # 選択中の足の番号 (最初, 最後)
        self.selection_color = SELECTION_COLOR
        self.selection_label: Optional[QtWidgets.QLabel] = None
        self.hints: list = []  # 分析の結果を示す線
        self.shapes: List[dr.Shape] = []     # 表示中の銘柄の図形
        self.selected: Optional[dr.Shape] = None
        self.tool = ""
        self.shape_color, self.shape_width = dr.DEFAULT_COLOR, dr.DEFAULT_WIDTH
        self.pinned: Optional[dt.date] = None  # 縦の線を残している日
        self._shape_items: list = []
        self._drag = None  # 動かしている図形: (図形, 動かす点の番号, 始めの位置)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

        self.info = QtWidgets.QLabel()
        self.info.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.info)
        layout.addWidget(self.splitter, 1)
        self._build_panes()

    @property
    def price(self) -> pg.PlotItem:
        return self.panes[0].plot

    @property
    def has_volume(self) -> bool:
        return any(p.indicator and p.indicator.key == "volume" for p in self.panes)

    # --- 組み立て ---

    def _build_panes(self) -> None:
        for pane in self.panes:
            pane.widget.setParent(None)
            pane.widget.deleteLater()
        wanted = [i for i in self.indicators if i.spec.place == ind.PANE]
        if self.data is not None and not self.data.volume.any():  # 為替には出来高がない
            wanted = [i for i in wanted if i.key != "volume"]
        self.panes = [Pane(None)] + [Pane(i) for i in wanted]
        for n, pane in enumerate(self.panes):
            self.splitter.addWidget(pane.widget)
            self.splitter.setStretchFactor(n, 4 if n == 0 else 1)
            pane.plot.getViewBox().sigXRangeChanged.connect(self._x_changed)
            pane.widget.scene().sigMouseMoved.connect(
                lambda pos, p=pane: self._mouse_moved(p, pos))
            pane.plot.showAxis("bottom", n == len(self.panes) - 1)
            box = pane.plot.getViewBox()
            box.swept.connect(lambda *a, main=n == 0: self._swept(main, *a))
            box.clicked.connect(lambda at, main=n == 0: self._clicked(main, at))
            box.menu_asked.connect(self._menu_asked)
        self.selection = None
        self.hints = []
        self._shape_items = []
        self._drag = None
        self.selection_label = QtWidgets.QLabel(self.panes[0].widget)
        self.selection_label.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.selection_label.setStyleSheet(
            "background:white; border:1px solid #888; border-radius:4px; padding:3px 8px;"
            "color:black; font-weight:bold;")
        self.selection_label.hide()
        self.panes[0].value_axis.zoomed.connect(self.zoom_y)
        self.splitter.setSizes([400] + [100] * (len(self.panes) - 1))

    def set_indicators(self, items: List[ind.Indicator]) -> None:
        self.indicators = list(items)
        keep = self.price.viewRange()[0] if self.data else None
        self.set_data(self.data, self.decimals)
        if keep:
            self.price.setXRange(*keep, padding=0)

    def set_data(self, data: Optional[ChartData], decimals: int = 1,
                 keep_width: bool = False) -> None:
        width = None
        if keep_width and self.data:
            x0, x1 = self.price.viewRange()[0]
            width = x1 - x0
        self.data = data if data else None
        self.decimals = decimals
        self.auto_y = True
        self.values = [list(i.spec.compute(self.data, i.params)) for i in self.indicators] \
            if self.data else []
        self._build_panes()
        if not self.data:
            self.info.setText("<br>")
            return
        self.panes[0].plot.addItem(CandleItem(self.data))
        for indicator, values in zip(self.indicators, self.values):
            if indicator.spec.place == ind.OVERLAY:
                self._draw(self.panes[0], indicator, values)
        for pane in self.panes[1:]:
            values = self.values[next(n for n, i in enumerate(self.indicators) if i is pane.indicator)]
            self._draw(pane, pane.indicator, values)
            if pane.indicator.key in ("rsi", "stoch"):
                for level in ((30, 70) if pane.indicator.key == "rsi" else (20, 80)):
                    pane.plot.addItem(pg.InfiniteLine(
                        level, angle=0, pen=pg.mkPen("#cccccc", style=QtCore.Qt.PenStyle.DashLine)),
                        ignoreBounds=True)
        for pane in self.panes:
            pane.date_axis.set_data(self.data)
        n = len(self.data)
        right = n - 0.5 + self._right_space()
        for pane in self.panes:
            pane.plot.setLimits(xMin=-0.5 - MIN_BARS, xMax=right,
                                minXRange=1, maxXRange=right + 0.5 + MIN_BARS)
        if width:
            self.price.setXRange(right - width, right, padding=0)
            self._sync_x()
            self._fit_y()
        else:
            self.show_bars(INITIAL_BARS)
        self._draw_notes()
        self._draw_shapes()
        self._show_pin()

    def set_notes(self, marks: list, memos: list, mode: str) -> None:
        """売買の印 (日付, +1/-1) と理由メモ (日付, 文章)。次の set_data から表示する。"""
        self.marks, self.memos, self.memo_mode = marks, memos, mode

    def _draw_notes(self) -> None:
        index = {d: i for i, d in enumerate(self.data.dates)}
        plot = self.panes[0].plot
        for date, side in self.marks:
            if date in index:
                i = index[date]
                item = pg.TextItem("▲" if side > 0 else "▼", color=UP if side > 0 else DOWN,
                                   anchor=(0.5, 0) if side > 0 else (0.5, 1))
                item.setPos(i, float(self.data.low[i] if side > 0 else self.data.high[i]))
                plot.addItem(item, ignoreBounds=True)
        if self.memo_mode == "非表示":
            return
        for date, text in self.memos:
            if date in index:
                i = index[date]
                short = text if len(text) <= 20 else text[:19] + "…"
                item = pg.TextItem(short if self.memo_mode == "全文" else "T", color="#444444",
                                   anchor=(0.5, 2.0))
                item.setToolTip(text)
                item.setPos(i, float(self.data.high[i]))
                plot.addItem(item, ignoreBounds=True)

    def _draw(self, pane: Pane, indicator: ind.Indicator, values: list) -> None:
        for line, color, width, y in zip(indicator.spec.lines, indicator.colors,
                                         indicator.widths, values):
            if line.style == "bars":
                pane.plot.addItem(HistItem(y, color))
            elif line.style == "dots":
                ok = np.flatnonzero(np.isfinite(y))
                pane.plot.addItem(pg.ScatterPlotItem(ok, y[ok], size=width, pen=None,
                                                     brush=pg.mkBrush(color)))
            else:
                pane.plot.plot(np.arange(len(y)), y, pen=pg.mkPen(color, width=width),
                               connect="finite")
            pane.series.append(y)
        if indicator.key == "ichimoku":
            self._draw_cloud(pane, values[2], values[3])

    @staticmethod
    def _draw_cloud(pane: Pane, a: np.ndarray, b: np.ndarray) -> None:
        """先行スパンAとBの間を薄く塗る (雲)。"""
        ok = np.flatnonzero(np.isfinite(a) & np.isfinite(b))
        if len(ok):
            fill = pg.FillBetweenItem(pg.PlotCurveItem(ok, a[ok]), pg.PlotCurveItem(ok, b[ok]),
                                      brush=pg.mkBrush(128, 128, 128, 45))
            fill.setZValue(-10)
            pane.plot.addItem(fill, ignoreBounds=True)

    def _right_space(self) -> int:
        """最新の足より先まで伸びる線 (一目均衡表の先行スパン) が入るように空ける。"""
        ahead = [len(y) - len(self.data) for values in self.values for y in values]
        return max([RIGHT_SPACE, *ahead])

    # --- 表示する範囲 ---

    def show_bars(self, count: int) -> None:
        """最新の足から count 本を表示する。"""
        if not self.data:
            return
        n = len(self.data)
        space = self._right_space() if count >= MIN_BARS else 0
        right = n - 0.5 + space
        left = n - 0.5 - count if count < n else -0.5
        if count >= MIN_BARS:
            left = min(left, right - MIN_BARS)
        self.price.setXRange(left, right, padding=0)
        self._sync_x()
        self._fit_y()

    def show_period(self, name: str) -> None:
        if self.data:
            self.auto_y = True
            self.show_bars(period_bars(self.data.dates, name))

    def zoom_x(self, factor: float) -> None:
        if self.data:
            x0, x1 = self.price.viewRange()[0]
            width = max(MIN_BARS, (x1 - x0) * factor)
            self.price.setXRange(x1 - width, x1, padding=0)

    def zoom_y(self, factor: float) -> None:
        if not self.data:
            return
        self.auto_y = False
        y0, y1 = self.price.viewRange()[1]
        mid, half = (y0 + y1) / 2, (y1 - y0) / 2 * factor
        self.price.setYRange(mid - half, mid + half, padding=0)

    def fit(self) -> None:
        """縦軸を自動に戻す。"""
        self.auto_y = True
        self._fit_y()

    # --- 図形 ---

    def set_shapes(self, shapes: List[dr.Shape]) -> None:
        """銘柄の図形を入れ替える。次の set_data から表示する。"""
        self.shapes, self.selected = list(shapes), None

    @property
    def shown_shapes(self) -> List[dr.Shape]:
        return [s for s in self.shapes if self.data and s.visible(self.data.dates[-1])]

    def set_tool(self, tool: str) -> None:
        self.tool = tool
        if tool:
            self.selected = None
            self.clear_selection()
            self._draw_shapes()
        shape = QtCore.Qt.CursorShape.CrossCursor if tool else QtCore.Qt.CursorShape.ArrowCursor
        self.panes[0].widget.viewport().setCursor(shape)
        self.tool_changed.emit(tool)

    def set_shape_color(self, color: str) -> None:
        """これから描く図形の色。図形を選んでいれば、その色も変える。"""
        self.shape_color = color
        self._restyle("color", color)

    def set_shape_width(self, width: float) -> None:
        self.shape_width = width
        self._restyle("width", width)

    def _restyle(self, name: str, value) -> None:
        if self.selected is not None:
            setattr(self.selected, name, value)
            self._draw_shapes()
            self.shapes_changed.emit()

    def delete_shape(self) -> bool:
        if self.selected is None:
            return False
        self.shapes = [s for s in self.shapes if s is not self.selected]
        self.selected = None
        self._draw_shapes()
        self.shapes_changed.emit()
        return True

    def clear_shapes(self) -> None:
        self.shapes, self.selected = [], None
        self._draw_shapes()
        self.shapes_changed.emit()

    def _pixels(self, x: float, y: float) -> tuple:
        p = self.price.getViewBox().mapViewToScene(QtCore.QPointF(x, y))
        return p.x(), p.y()

    def _shape_at(self, at: QtCore.QPointF) -> Optional[dr.Shape]:
        """クリックした所に一番近い図形。離れていれば None。"""
        x, y = self._pixels(at.x(), at.y())
        best, near = None, GRAB + 1e-9
        for s in self.shown_shapes:
            spots = [self._pixels(*p) for p in s.positions(self.data.dates)]
            d = dr.distance(s, spots, x, y) - s.width / 2
            if d <= near:
                best, near = s, d
        return best

    def _point(self, at: QtCore.QPointF) -> tuple:
        i = max(0, min(len(self.data) - 1, int(round(at.x()))))
        return self.data.dates[i], float(at.y())

    def _clicked(self, main: bool, at: QtCore.QPointF) -> None:
        self.setFocus()
        if main and self.data and self.tool == dr.HLINE:
            self._add_shape([self._point(at)])
            return
        if self.tool:
            return  # 直線と矩形はドラッグで描く
        self.selected = self._shape_at(at) if main and self.data else None
        self._draw_shapes()
        if self.selected is None:
            self.clear_selection()
            self.toggle_pin(int(round(at.x())))

    def toggle_pin(self, i: int) -> None:
        """i 番目の足に縦の線を残す。同じ足なら消す。"""
        if not self.data or not 0 <= i < len(self.data):
            return
        date = self.data.dates[i]
        self.pinned = None if date == self.pinned else date
        self._show_pin()

    @property
    def pinned_index(self) -> Optional[int]:
        """縦の線の足の番号。表示中のデータにその日がなければ None。"""
        if self.pinned is None or not self.data:
            return None
        i = bisect.bisect_left(self.data.dates, self.pinned)
        return i if i < len(self.data) and self.data.dates[i] == self.pinned else None

    def _show_pin(self) -> None:
        i = self.pinned_index
        for pane in self.panes:
            pane.pin.setVisible(i is not None)
            if i is not None:
                pane.pin.setPos(i)
        self._show_info(self._resting_index())

    def _resting_index(self) -> int:
        """カーソルがチャートの外にあるとき、上に数値を出す足。"""
        i = self.pinned_index
        return len(self.data) - 1 if i is None else i

    def _swept(self, main: bool, start, now, first: bool, last: bool) -> None:
        if not self.data:
            return
        if self.tool and main:
            points = [self._point(now)] if self.tool == dr.HLINE else [self._point(start), self._point(now)]
            if not last:
                self._draw_shapes(dr.Shape(self.tool, points, self.shape_color, self.shape_width))
            elif len(points) == 1 or points[0] != points[1]:
                self._add_shape(points)
            return
        if self.tool:
            return
        if first:
            self._drag = self._grab(start) if main else None
        if self._drag is None:
            self.select_range(start.x(), now.x())
            return
        self._move_shape(start, now)
        if last:
            self._drag = None
            self.shapes_changed.emit()

    def _grab(self, at: QtCore.QPointF) -> Optional[tuple]:
        """選んでいる図形の上でドラッグを始めたか。端の近くならその端だけを動かす。"""
        s = self.selected
        if s is None or self._shape_at(at) is not s:
            return None
        x, y = self._pixels(at.x(), at.y())
        spots = s.positions(self.data.dates)
        end = None
        if s.kind != dr.HLINE:
            gaps = [np.hypot(a - x, b - y) for a, b in (self._pixels(*p) for p in spots)]
            if min(gaps) <= 2 * GRAB:
                end = int(np.argmin(gaps))
        return s, end, spots

    def _move_shape(self, start, now) -> None:
        shape, end, spots = self._drag
        dx, dy = int(round(now.x() - start.x())), now.y() - start.y()
        moving = [n for n in range(len(spots)) if end is None or n == end]
        xs = [spots[n][0] for n in moving]
        dx = max(-min(xs), min(len(self.data) - 1 - max(xs), dx))  # 形を保ったまま足のある範囲に収める
        points = list(shape.points)
        for n in moving:
            points[n] = self.data.dates[spots[n][0] + dx], float(spots[n][1] + dy)
        shape.points = points
        self._draw_shapes()

    def _add_shape(self, points: list) -> None:
        shape = dr.Shape(self.tool, points, self.shape_color, self.shape_width)
        self.shapes.append(shape)
        self.set_tool("")  # 1つ描いたら選択に戻る
        self.selected = shape
        self._draw_shapes()
        self.shapes_changed.emit()

    def _draw_shapes(self, draft: Optional[dr.Shape] = None) -> None:
        for item in self._shape_items:
            self.price.removeItem(item)
        self._shape_items = []
        for s in self.shown_shapes + ([draft] if draft else []):
            spots = s.positions(self.data.dates)
            pen = pg.mkPen(s.color, width=s.width)
            if s.kind == dr.HLINE:
                item = pg.InfiniteLine(spots[0][1], angle=0, pen=pen)
            elif s.kind == dr.LINE:
                item = pg.PlotCurveItem(*[list(v) for v in zip(*spots)], pen=pen)
            else:
                (x0, y0), (x1, y1) = spots
                item = QtWidgets.QGraphicsRectItem(
                    QtCore.QRectF(min(x0, x1), min(y0, y1), abs(x1 - x0), abs(y1 - y0)))
                item.setPen(pen)
                fill = QtGui.QColor(s.color)
                fill.setAlpha(28)
                item.setBrush(pg.mkBrush(fill))
            self._add_item(item, 10)
            if s is self.selected:
                x, y = zip(*spots)
                self._add_item(pg.ScatterPlotItem(x, y, symbol="s", size=10, pen=pg.mkPen(s.color, width=2),
                                                  brush=pg.mkBrush("w")), 11)

    def _add_item(self, item, z: int) -> None:
        item.setZValue(z)
        item.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
        self.price.addItem(item, ignoreBounds=True)
        self._shape_items.append(item)

    # --- 期間の選択と右クリック ---

    def select_range(self, x0: float, x1: float) -> None:
        """x0 から x1 までにある足を選ぶ。"""
        if not self.data:
            return
        n = len(self.data)
        first, last = sorted((int(round(x0)), int(round(x1))))
        if last < 0 or first >= n:
            self.clear_selection()
            return
        self.selection = max(0, first), min(n - 1, last)
        self._show_selection()

    def clear_selection(self) -> None:
        self.selection = None
        for pane in self.panes:
            pane.region.hide()
        if self.selection_label:
            self.selection_label.hide()

    def show_hint(self, points: list, lines: list) -> None:
        """分析で見つけた形 (折れ線) と補助線 (点線) を重ねる。前の線は消す。"""
        self.clear_hint()
        pens = [(points, pg.mkPen(HINT_COLOR, width=3))] + [
            (line, pg.mkPen(HINT_COLOR, width=2, style=QtCore.Qt.PenStyle.DashLine)) for line in lines]
        for pts, pen in pens:
            if not pts:
                continue
            x, y = zip(*pts)
            item = pg.PlotDataItem(x, y, pen=pen, symbol="o" if len(pts) == 1 else None,
                                   symbolSize=14, symbolPen=pen, symbolBrush=None)
            item.setZValue(20)
            self.price.addItem(item, ignoreBounds=True)
            self.hints.append(item)

    def clear_hint(self) -> None:
        for item in self.hints:
            self.price.removeItem(item)
        self.hints = []

    def set_selection_color(self, color: str) -> None:
        self.selection_color = color
        if self.selection:
            self._show_selection()

    @property
    def selection_text(self) -> str:
        if not self.selection or not self.data:
            return ""
        first, last = self.selection
        return (f"{last - first + 1:,}本（{self.data.dates[first]:%Y/%m/%d}"
                f" 〜 {self.data.dates[last]:%Y/%m/%d}）")

    def _show_selection(self) -> None:
        first, last = self.selection
        color = QtGui.QColor(self.selection_color)
        color.setAlpha(SELECTION_ALPHA)
        for pane in self.panes:
            pane.region.setBrush(pg.mkBrush(color))
            pane.region.setRegion((first - 0.5, last + 0.5))
            pane.region.show()
        label = self.selection_label
        label.setText(self.selection_text)
        label.adjustSize()
        self._place_selection_label()
        label.show()

    def _place_selection_label(self) -> None:
        if not self.selection:
            return
        pane = self.panes[0]
        middle = QtCore.QPointF(sum(self.selection) / 2, self.price.viewRange()[1][1])
        x = pane.widget.mapFromScene(self.price.getViewBox().mapViewToScene(middle)).x()
        label = self.selection_label
        x = max(0, min(x - label.width() // 2, pane.widget.width() - label.width()))
        label.move(x, 24)

    def _menu_asked(self, x: float, pos) -> None:
        i = int(round(x))
        if self.data and 0 <= i < len(self.data):
            self.menu_asked.emit(i, pos)

    def _x_changed(self, box, *_args) -> None:
        if self._syncing or not self.data:
            return
        self._sync_x(box)
        self._fit_y()
        self._place_selection_label()

    def _sync_x(self, source=None) -> None:
        source = source or self.price.getViewBox()
        x0, x1 = source.viewRange()[0]
        self._syncing = True
        try:
            for pane in self.panes:
                if pane.plot.getViewBox() is not source:
                    pane.plot.setXRange(x0, x1, padding=0)
        finally:
            self._syncing = False

    def _fit_y(self) -> None:
        if not self.data:
            return
        x0, x1 = self.price.viewRange()[0]
        start, stop = self.data.clip(x0, x1)
        ahead = max(stop, int(np.ceil(x1))) if stop == len(self.data) else stop
        if self.auto_y:
            r = value_range([self.data.low, self.data.high], start, stop)
            lines = value_range(self.panes[0].series, start, ahead, margin=0)
            if r:
                if lines:
                    r = min(r[0], lines[0]), max(r[1], lines[1])
                self.price.setYRange(*r, padding=0)
        for pane in self.panes[1:]:
            key = pane.indicator.key
            if key in ("rsi", "stoch"):
                pane.plot.setYRange(0, 100, padding=0.05)
                continue
            r = value_range(pane.series, start, stop, margin=0)
            if not r:
                continue
            if key == "volume":
                pane.plot.setYRange(0, max(r[1], 0) * 1.1 or 1.0, padding=0)
            else:
                pane.plot.setYRange(min(r[0], 0), max(r[1], 0), padding=0.08)

    # --- 数値の表示 ---

    def _mouse_moved(self, pane: Pane, pos: QtCore.QPointF) -> None:
        if not self.data or pane not in self.panes:
            return
        inside = pane.plot.sceneBoundingRect().contains(pos)
        i = int(round(pane.plot.getViewBox().mapSceneToView(pos).x())) if inside else -1
        hit = 0 <= i < len(self.data)
        for p in self.panes:
            p.cursor.setVisible(hit)
            if hit:
                p.cursor.setPos(i)
        self._show_info(i if hit else self._resting_index())

    def _show_info(self, i: int) -> None:
        d = self.data
        assert d is not None

        def price(v: float) -> str:
            return format_price(v, self.decimals)

        def colored(color: str, text: str) -> str:
            return f"<span style='color:{color}'>{text}</span>"

        parts = [f"<b>{d.dates[i]:%Y/%m/%d}</b>（{'月火水木金土日'[d.dates[i].weekday()]}）",
                 f"始 {price(d.open[i])}", f"高 {price(d.high[i])}",
                 f"安 {price(d.low[i])}", f"終 <b>{price(d.close[i])}</b>"]
        if i and d.close[i - 1]:
            diff = d.close[i] - d.close[i - 1]
            color = UP if diff > 0 else DOWN if diff < 0 else "#888888"
            parts.append(colored(color, f"前日比 {diff:+,.{self.decimals}f}"
                                        f"（{diff / d.close[i - 1]:+.2%}）"))
        if d.volume.any():
            parts.append(f"出来高 {d.volume[i]:,.0f}")

        legend = []
        for indicator, values in zip(self.indicators, self.values):
            if indicator.spec.place != ind.OVERLAY:
                continue
            nums = " ".join(price(y[i]) if np.isfinite(y[i]) else "-" for y in values)
            legend.append(colored(indicator.colors[0], f"{indicator.title}：{nums}"))
        for pane in self.panes[1:]:
            values = self.values[next(n for n, x in enumerate(self.indicators) if x is pane.indicator)]
            if pane.indicator.key == "volume":
                text = f"出来高 {d.volume[i]:,.0f}"
            else:
                nums = "  ".join(
                    colored(c, f"{y[i]:,.2f}" if np.isfinite(y[i]) else "-")
                    for c, y in zip(pane.indicator.colors, values))
                text = f"{pane.indicator.title}  {nums}"
            pane.label.setHtml(f"<span style='color:#444444'>{text}</span>")
        gap = "&nbsp;&nbsp; "
        # 行数が変わるとチャートの高さが動くので、指標がなくても2行にする
        self.info.setText(gap.join(parts) + "<br>" + (gap.join(legend) or "&nbsp;"))
