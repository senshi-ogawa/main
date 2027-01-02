"""ローソク足とインジケータのチャート。

ホイールで拡大縮小、トラックパッドの横スワイプか Shift + ドラッグで期間を移動する。
左ドラッグは期間の選択 (網がけと本数の表示)、右クリックはメニュー。
クリックした日には縦の線が残る。同じ日をもう一度クリックするか Esc で消える。
描画の道具を選んでいる間の左ドラッグは図形を描き、選んだ図形の上では図形を動かす。
縦軸は見えている範囲に自動で合わせる。右の価格の目盛りをドラッグかホイールすると手動になる。
下の枠 (出来高・RSI など) は横軸を共有し、境界をドラッグして高さを変えられる。
"""
from __future__ import annotations

import bisect
import datetime as dt
import math
from dataclasses import replace
from typing import Callable, List, Optional

import numpy as np
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from .. import drawings as dr
from .. import indicators as ind
from .. import stall
from ..ask_ai import day_name
from ..hourly import full, is_hourly, words
from ..chart_data import ChartData, date_ticks, format_price, period_bars, value_range
from .floating_box import FloatingBox
from .shape_layer import ShapeLayer
from . import fonts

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
LEVEL_COLOR = "#b06a00"    # 損益がゼロになる株価
RESERVE_COLORS = {1: "#d6303a", -1: "#1f6fc4"}  # 予約注文の線。買いは赤、売りは青
STALL_COLOR = "#00808a"    # 停滞 (もみ合い) の上限と下限
ADVICE_COLOR = "#3a6ea5"   # 予想の手法の節目とレンジ
ADVICE_SPACE = 12          # 予想レンジを描くために、右に空ける本数
STALL_KEEP = 5             # 抜けた後、札を残す日数
LEVEL_POS = 0.98           # その札の最初の位置。右端の近く
HINT_COLOR = "#ff0a78"     # 分析で見つけた形
HINT_GLOW = "#ffe600"      # その下に敷く明るい帯
PIN_COLOR = "#333333"     # クリックした日に残る縦の線
MAGNET = 14              # 吸着する距離 (画素)
UNDO_LIMIT = 50
MAX_TURN_LABELS = 80     # ジグザグの山と谷に価格を書く数 (新しい方から)
GRAB = 7                 # 図形の線からこの画素数以内なら選べる
AXIS_WIDTH = 76
BODY = 0.35              # 足の幅の半分


class DateAxis(pg.AxisItem):
    def __init__(self) -> None:
        super().__init__(orientation="bottom")
        self.data: Optional[ChartData] = None
        self.hidden = False  # 日付の代わりに「何日前」と書く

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
        if self.hidden:
            return [day_name(self.data, int(v), True) for v in values]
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

    drawing = False   # 描画の道具を選んでいる間は、Shift + ドラッグも図形に使う
    shift = False

    def mouseDragEvent(self, ev, axis=None) -> None:
        self.shift = bool(ev.modifiers() & QtCore.Qt.KeyboardModifier.ShiftModifier)
        if axis is None and ev.button() == QtCore.Qt.MouseButton.LeftButton and (self.drawing or not self.shift):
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


class LevelLabel(pg.InfLineLabel):
    """横線の札。線に沿って左右にだけドラッグできる。position は 0 (左端) から 1 (右端)。"""

    def __init__(self, line: pg.InfiniteLine, text: str, position: float, dropped: Callable[[float], None], **options) -> None:
        self.dropped = dropped  # 動かし終えた位置を渡す
        super().__init__(line, text, movable=True, position=position, **options)
        self.setCursor(QtCore.Qt.CursorShape.SizeHorCursor)
        self.setToolTip("左右にドラッグして動かせます")

    def updatePosition(self) -> None:
        # 端でも札が切れないように、位置に合わせて札の中の基準点をずらす
        self.anchors = [(self.orthoPos, 1), (self.orthoPos, 0)]
        super().updatePosition()

    def mouseDragEvent(self, ev) -> None:
        box = self.getViewBox()
        if ev.button() != QtCore.Qt.MouseButton.LeftButton or box.drawing:  # 図形を描いている間は、描くほうを優先
            ev.ignore()
            return
        ev.accept()
        if ev.isStart():
            self._from = self.orthoPos
        room = box.sceneBoundingRect().width() - self.sceneBoundingRect().width()
        moved = ev.scenePos().x() - ev.buttonDownScenePos().x()  # 縦の動きは使わない
        self.setPosition(min(1.0, max(0.0, self._from + moved / max(room, 1.0))))
        if ev.isFinish():
            self.dropped(self.orthoPos)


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
    level_moved = QtCore.Signal(float)       # 「損益ゼロ」の札を動かし終えた
    shape_selected = QtCore.Signal()         # 選んでいる図形が変わった
    time_moved = QtCore.Signal()  # 横の表示範囲か、動かせる範囲が変わった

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
        self.level: Optional[float] = None  # 練習で全体の損益がゼロになる株価
        self.level_line: Optional[pg.InfiniteLine] = None
        self.reserves: list = []            # 予約注文 (値段, 札の文字, 買い +1 / 売り -1)
        self.reserve_lines: list = []
        self.level_pos = LEVEL_POS          # その札の左右の位置 (0〜1)
        self.advice_zigzag = False          # ジグザグの手法を選んでいるか
        self.advice_lines: list = []        # 予想の手法の節目 (価格, 名前, 重なった数, 重要度)
        self.advice_ranges: list = []       # 予想レンジ (下, 上, 何日後)
        self.advice_items: list = []
        self.advice_labels: list = []
        self.hidden = False                 # 撮影のとき、日付を伏せる
        self.show_stalls = True             # 停滞の線を出すか
        self.stalls: List[stall.Stall] = []
        self.stall_items: list = []
        self.hints: list = []  # 分析の結果を示す線
        self.shapes: List[dr.Shape] = []     # 表示中の銘柄の図形
        self.selected: Optional[dr.Shape] = None
        self.tool = ""
        self.draft: Optional[dr.Shape] = None  # 描いている途中の図形
        self.style: dict = {}                # これから描く図形の色や太さなど
        self.icon = next(iter(dr.ICONS))
        self.magnet = False                  # 高値・安値に吸着する
        self.keep_tool = False               # 1つ描いても道具を選んだままにする
        self.ask_text: Callable[[str], str] = lambda text: text  # 文字を入力してもらう
        self._undo: list = []
        self._shapes_owner = ""     # 図形がどの銘柄のものか
        self._before: list = []              # 最後に保存したときの図形
        self._hover: Optional[int] = None    # カーソルのある足
        self.pinned: Optional[dt.date] = None  # 縦の線を残している日
        self._layer: Optional[ShapeLayer] = None
        self.limit = None  # これより先に描いた図形を出さない時刻。None なら最後の足まで
        self._sweeping = False      # ドラッグの途中か
        self._drag_off = False      # 図形を動かしている途中で取りやめた。指を離すまで何もしない
        self._drag = None  # 動かしている図形: (図形, 動かす点の番号, 始めの位置)
        self.setFocusPolicy(QtCore.Qt.FocusPolicy.StrongFocus)

        self.info = QtWidgets.QLabel()
        self.info.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.info.setWordWrap(True)          # 文字を大きくしても、窓の幅を押し広げない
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
        self.level_line = None
        self.reserve_lines = []
        self.hints = []
        self._drag = self.draft = self._hover = None
        self.stall_items, self.advice_items, self.advice_labels = [], [], []
        self.panes[0].plot.getViewBox().sigYRangeChanged.connect(lambda *_: self._place_advice())
        self._layer = ShapeLayer(self, self.panes[0].plot.getViewBox())
        self.panes[0].plot.getViewBox().drawing = bool(self.tool)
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
            self.time_moved.emit()
            return
        self.panes[0].plot.addItem(CandleItem(self.data))
        for indicator, values in zip(self.indicators, self.values):
            if indicator.spec.place == ind.OVERLAY:
                self._draw(self.panes[0], indicator, values)
        for pane in self.panes[1:]:
            values = self.values[next(n for n, i in enumerate(self.indicators) if i is pane.indicator)]
            self._draw(pane, pane.indicator, values)
            if pane.indicator.key in ("rsi", "stoch"):
                low, high = (30, 70) if pane.indicator.key == "rsi" else (20, 80)
                for level, name in ((low, "売られすぎの目安"), (high, "買われすぎの目安")):
                    pane.plot.addItem(pg.InfiniteLine(
                        level, angle=0, pen=pg.mkPen("#cccccc", style=QtCore.Qt.PenStyle.DashLine),
                        label=f"{level} {name}",
                        labelOpts={"position": 1.0, "anchors": [(1, 0.5), (1, 0.5)], "color": "#888888"}),
                        ignoreBounds=True)
        for pane in self.panes:
            pane.date_axis.set_data(self.data)
        right = self._set_limits()
        if width:
            self.price.setXRange(right - width, right, padding=0)
            self._sync_x()
            self._fit_y()
        else:
            self.show_bars(INITIAL_BARS)
        self._draw_notes()
        self.stalls = stall.find(self.data)
        self._draw_stalls()
        self._draw_advice()
        self._draw_level()
        self._draw_reserves()
        self._draw_shapes()
        self._show_pin()

    def shoot(self, hidden: bool) -> QtGui.QPixmap:
        """チャートだけの画像。上に浮かぶ箱は写さない。hidden なら日付を「何日前」に替える。"""
        boxes = [w for w in self.findChildren(QtWidgets.QWidget, options=QtCore.Qt.FindChildOption.FindDirectChildrenOnly)
                 if isinstance(w, FloatingBox) and w.isVisible()]

        def switch(on: bool) -> None:
            self.hidden = on
            for pane in self.panes:
                pane.date_axis.hidden = on
                pane.date_axis.picture = None
                pane.date_axis.update()
            self._refresh_info()

        if hidden and self.selection_label.isVisible():
            boxes.append(self.selection_label)  # 選んだ範囲の日付が書いてある
        for box in boxes:
            box.hide()
        switch(hidden)
        try:
            return self.grab()
        finally:
            switch(False)
            for box in boxes:
                box.show()

    def set_show_stalls(self, on: bool) -> None:
        self.show_stalls = on
        self._draw_stalls()

    def _draw_stalls(self) -> None:
        """停滞の上限と下限の線。わかる前の日は点線、わかった日からは実線。縦軸の範囲は変えない。"""
        for item in self.stall_items:
            self.price.removeItem(item)
        self.stall_items = []
        if not self.show_stalls or self.data is None or not self.stalls:
            return

        def add(item, z: float) -> None:
            item.setZValue(z)
            self.price.addItem(item, ignoreBounds=True)
            self.stall_items.append(item)

        for style, width, ends in ((QtCore.Qt.PenStyle.DotLine, 1, lambda s: (s.start - 0.5, s.found)),
                                   (QtCore.Qt.PenStyle.SolidLine, 2, lambda s: (s.found, s.end + 0.5))):
            x = [v for s in self.stalls for _ in (s.low, s.high) for v in ends(s)]
            y = [v for s in self.stalls for price in (s.low, s.high) for v in (price, price)]
            add(pg.PlotCurveItem(np.array(x, dtype=float), np.array(y), connect="pairs",
                                 pen=pg.mkPen(STALL_COLOR, width=width, style=style)), 2)
        last, n = self.stalls[-1], len(self.data)
        if last.end < n - 1 - STALL_KEEP:
            return
        tint = QtGui.QColor(STALL_COLOR)
        tint.setAlpha(22)
        add(pg.BarGraphItem(x0=[last.start - 0.5], x1=[last.end + 0.5], y0=[last.low], y1=[last.high],
                            brush=pg.mkBrush(tint), pen=pg.mkPen(None)), -12)
        # 札は左に置く。停滞の前の株価は線の外にあるので、足と重なりにくく、抜けた日の足も隠さない
        state = {1: "停滞を上に抜けた", -1: "停滞を下に抜けた", 0: "停滞中"}[last.broke]
        label = pg.TextItem(f"{state}\n上限 {last.high:,.{self.decimals}f}\n下限 {last.low:,.{self.decimals}f}",
                            color="w" if last.broke else STALL_COLOR,
                            fill=pg.mkBrush(STALL_COLOR if last.broke else "#ffffffd0"), anchor=(1, 0.5))
        label.setPos(last.start - 1, (last.low + last.high) / 2)
        add(label, 4)

    def set_advice(self, lines: list, ranges: list) -> None:
        """予想の手法の線とレンジを入れ替える。右端を見ているときは、レンジの分だけ右を空ける。"""
        if (lines, ranges) == (self.advice_lines, self.advice_ranges):
            return
        old = self._right_space() if self.data else 0
        self.advice_lines, self.advice_ranges = lines, ranges
        if not self.data:
            return
        x0, x1 = self.price.viewRange()[0]
        at_end = x1 >= len(self.data) - 0.5 + old - 0.6
        right = self._set_limits()
        if at_end:
            self.price.setXRange(right - (x1 - x0), right, padding=0)
            self._sync_x()
        self._draw_advice()
        self._fit_y()

    def _draw_advice(self) -> None:
        for item in self.advice_items:
            self.price.removeItem(item)
        self.advice_items, self.advice_labels = [], []
        if self.data is None:
            return

        def add(item, z: float) -> None:
            item.setZValue(z)
            self.price.addItem(item, ignoreBounds=True)
            self.advice_items.append(item)

        if self.advice_zigzag and not any(i.key == "zigzag" for i in self.indicators):
            spec = ind.SPECS["zigzag"]
            for item in self._zigzag_lines(ind.ZIGZAG_PERCENT, [l.color for l in spec.lines], [l.width for l in spec.lines]):
                add(item, 0.5)
        for price, name, count, level in self.advice_lines:
            name = words(name, self.data.hourly)
            # 重要なほど太く濃く。参考の線は細い点線にして目立たせない
            color = QtGui.QColor(ADVICE_COLOR)
            if level == 3:
                color.setAlpha(150)
            style = QtCore.Qt.PenStyle.DotLine if level == 3 else QtCore.Qt.PenStyle.DashLine
            line = pg.InfiniteLine(price, angle=0, pen=pg.mkPen(color, width={1: 2.5, 2: 1.2, 3: 1}[level], style=style))
            add(line, 1)
            mark = {1: "◎", 2: "", 3: ""}[level]
            label = pg.TextItem(f"{mark}{price:,.{self.decimals}f} {name if len(name) <= 24 else name[:23] + '…'}",
                                color=color, fill=pg.mkBrush("#ffffffd0"), anchor=(0, 0.5))
            add(label, 3)
            self.advice_labels.append((price, (4 - level) * 10 + count, label))
        n, step = len(self.data), (ADVICE_SPACE - 2) / max(1, len(self.advice_ranges))
        tint = QtGui.QColor(ADVICE_COLOR)
        tint.setAlpha(70)
        for k, (low, high, days) in enumerate(self.advice_ranges):
            x = n + 0.5 + step * (k + 0.5)
            add(pg.BarGraphItem(x=[x], width=min(step * 0.7, 2.0), y0=[low], y1=[high],
                                brush=pg.mkBrush(tint), pen=pg.mkPen(ADVICE_COLOR)), 1)
            label = pg.TextItem(f"{days}{'本' if self.data.hourly else '日'}後", color=ADVICE_COLOR, anchor=(0.5, 1))
            label.setPos(x, high)
            add(label, 3)
        self._place_advice()

    def _place_advice(self) -> None:
        """節目の札を左端にそろえ、重なるものは隠す。今の終値に近い線と、手法が重なる線を先に置く。"""
        if not self.advice_labels or not self.data:
            return
        x0, _x1 = self.price.viewRange()[0]
        y0, y1 = self.price.viewRange()[1]
        height = self.price.getViewBox().height() or 1
        now, used = float(self.data.close[-1]), []
        for price, _count, label in sorted(self.advice_labels, key=lambda a: (-a[1], abs(a[0] - now))):
            y = (price - y0) / ((y1 - y0) or 1) * height
            free = 8 <= y <= height - 8 and all(abs(y - other) >= 19 for other in used)
            label.setVisible(free)
            if free:
                used.append(y)
                label.setPos(x0, price)

    def set_level(self, price: Optional[float]) -> None:
        self.level = price
        self._draw_level()

    def set_level_pos(self, position: float) -> None:
        self.level_pos = min(1.0, max(0.0, position))
        if self.level_line is not None:
            self.level_line.label.setPosition(self.level_pos)

    def _level_dropped(self, position: float) -> None:
        self.level_pos = position
        self.level_moved.emit(position)

    def set_reserves(self, items: list) -> None:
        """予約注文の線。items は (値段, 札の文字, 買い +1 / 売り -1)。"""
        self.reserves = list(items)
        self._draw_reserves()

    def _draw_reserves(self) -> None:
        for line in self.reserve_lines:
            self.price.removeItem(line)
        self.reserve_lines = []
        if self.data is None:
            return
        for price, text, side in self.reserves:
            color = RESERVE_COLORS[1 if side > 0 else -1]
            line = pg.InfiniteLine(price, angle=0, movable=False,
                                   pen=pg.mkPen(color, width=1.5, style=QtCore.Qt.PenStyle.DotLine))
            line.label = pg.InfLineLabel(line, text, position=0.82, anchors=[(1, 1), (1, 1)],
                                         color="w", fill=pg.mkBrush(color))
            line.setZValue(3)
            self.price.addItem(line, ignoreBounds=True)
            self.reserve_lines.append(line)

    def _draw_level(self) -> None:
        """全体の損益がゼロになる株価の横線。縦軸の範囲は変えない。"""
        if self.level_line is not None:
            self.price.removeItem(self.level_line)
            self.level_line = None
        if self.level is None or self.data is None:
            return
        pen = pg.mkPen(LEVEL_COLOR, width=2, style=QtCore.Qt.PenStyle.DashLine)
        self.level_line = pg.InfiniteLine(self.level, angle=0, movable=False, pen=pen)
        self.level_line.label = LevelLabel(
            self.level_line, f"損益ゼロ {self.level:,.{self.decimals}f}", self.level_pos, self._level_dropped,
            color="w", fill=pg.mkBrush(LEVEL_COLOR))
        self.level_line.setZValue(3)
        self.price.addItem(self.level_line, ignoreBounds=True)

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
                item.setToolTip(fonts.tip(text))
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
                pen = pg.mkPen(color, width=width)
                if line.style == "dash":
                    pen.setStyle(QtCore.Qt.PenStyle.DashLine)
                pane.plot.plot(np.arange(len(y)), y, pen=pen, connect="finite")
            pane.series.append(y)
        if indicator.key == "ichimoku":
            self._draw_cloud(pane, values[2], values[3])
        if indicator.key == "zigzag":
            self._draw_turns(pane, indicator)

    def _draw_turns(self, pane: Pane, indicator: ind.Indicator) -> None:
        for item in self._turn_items(indicator.params["percent"], indicator.colors, indicator.widths):
            pane.plot.addItem(item, ignoreBounds=True)

    def _turn_items(self, percent: float, colors, widths) -> list:
        """ジグザグの山と谷に、点と価格を付ける。まだ決まっていない最後の1つは「未確定」と書く。"""
        d = self.data
        turns, pending = ind.zigzag_turns(d.high, d.low, percent)
        marks = [(t, True) for t in turns[-MAX_TURN_LABELS:]] + ([(pending, False)] if turns and pending else [])
        items = []
        for t, done in marks:
            color = colors[0 if done else 1]
            text = f"{'山' if t.kind > 0 else '谷'} {t.price:,.{self.decimals}f}" + ("" if done else "（未確定）")
            label = pg.TextItem(text, color=color, anchor=(0.5, 1.2) if t.kind > 0 else (0.5, -0.2))
            label.setPos(t.bar, t.price)
            items.append(label)
        if marks:
            items.append(pg.ScatterPlotItem([t.bar for t, _ in marks], [t.price for t, _ in marks], size=7,
                                            pen=pg.mkPen("#ffffff", width=1),
                                            brush=[pg.mkBrush(colors[0 if done else 1]) for _, done in marks]))
        return items

    def _zigzag_lines(self, percent: float, colors, widths) -> list:
        """ジグザグの線だけ (指標を出していないとき、手法の図として描く)。"""
        items = []
        for y, color, width, dash in zip(ind.zigzag(self.data, percent), colors, widths, (False, True)):
            pen = pg.mkPen(color, width=width)
            if dash:
                pen.setStyle(QtCore.Qt.PenStyle.DashLine)
            items.append(pg.PlotDataItem(np.arange(len(y)), y, pen=pen, connect="finite"))
        return items + self._turn_items(percent, colors, widths)

    def set_advice_zigzag(self, on: bool) -> None:
        """ジグザグの手法を選んでいる間は、指標を出していなくてもジグザグを描く。"""
        if on != self.advice_zigzag:
            self.advice_zigzag = on
            self._draw_advice()

    def _turn_text(self, indicator: ind.Indicator, i: int) -> str:
        """i 本目の足の日に分かっていた、直近の山と谷。"""
        d = self.data
        turns, _ = ind.zigzag_turns(d.high[:i + 1], d.low[:i + 1], indicator.params["percent"])
        parts = [f"{'山' if t.kind > 0 else '谷'} {t.price:,.{self.decimals}f}" for t in reversed(turns[-2:])]
        return "直近の " + "・".join(parts) if parts else "まだ折り返しがありません"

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
        return max([ADVICE_SPACE if self.advice_ranges else RIGHT_SPACE, *ahead])

    def time_limits(self) -> tuple:
        """横に動かせる範囲 (左端, 右端)。"""
        return -0.5 - MIN_BARS, len(self.data) - 0.5 + self._right_space()

    def _set_limits(self) -> float:
        """横に動かせる範囲を決める。右端の位置を返す。"""
        left, right = self.time_limits()
        for pane in self.panes:
            pane.plot.setLimits(xMin=left, xMax=right,
                                minXRange=1, maxXRange=right - left)
        self.time_moved.emit()
        return right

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

    def set_shapes(self, shapes: List[dr.Shape], owner: str = "") -> None:
        """銘柄 owner の図形を入れ替える。次の set_data から表示する。

        1日進めるなど、同じ銘柄を読み直しただけのときは、「元に戻す」の履歴を残す。
        """
        same = bool(owner) and owner == self._shapes_owner and list(shapes) == self.shapes
        self.shapes, self._shapes_owner = list(shapes), owner
        if not same:
            self._undo = []
        self._before = self._copies()
        self._select(None)

    def forget_undo(self) -> None:
        """「元に戻す」の履歴を捨てる。別の練習に入れ替えたとき。"""
        self._undo = []

    def _copies(self) -> List[dr.Shape]:
        return [replace(s, points=list(s.points)) for s in self.shapes]

    def _changed(self) -> None:
        """図形を変え終わった。元に戻せるよう、前の状態を残す。"""
        if self._before != self.shapes:
            self._undo = (self._undo + [self._before])[-UNDO_LIMIT:]
        self._before = self._copies()
        self._draw_shapes()
        self.shapes_changed.emit()

    def undo_shapes(self) -> bool:
        if not self._undo:
            return False
        self.shapes = self._undo.pop()
        self._before = self._copies()
        self._select(None)
        self.shapes_changed.emit()
        return True

    @property
    def shown_shapes(self) -> List[dr.Shape]:
        return [s for s in self.shapes if self.data and s.visible(self.limit or self.data.dates[-1])]

    def _select(self, shape: Optional[dr.Shape]) -> None:
        self.selected = shape
        self._draw_shapes()
        self.shape_selected.emit()

    def set_tool(self, tool: str) -> None:
        self.tool = tool
        self.draft = None
        self.price.getViewBox().drawing = bool(tool)
        if tool:
            self.clear_selection()
            self._select(None)
        self._draw_shapes()
        shape = QtCore.Qt.CursorShape.CrossCursor if tool else QtCore.Qt.CursorShape.ArrowCursor
        self.panes[0].widget.viewport().setCursor(shape)
        self.tool_changed.emit(tool)

    def set_style(self, name: str, value, done: bool = True) -> None:
        """これから描く図形の色や太さ。図形を選んでいれば、その図形も変える。

        つまみを動かしている途中は done を False にして、表示だけを変える。
        """
        self.style[name] = value
        if self.selected is not None:
            setattr(self.selected, name, value)
            self._draw_shapes()
            if done:
                self._changed()

    def set_text(self, text: str) -> None:
        if self.selected is not None and self.selected.kind in dr.WRITTEN and text.strip():
            self.selected.text = text
            self._changed()

    def set_price(self, price: float) -> None:
        """選んでいる水平線の価格を変える。"""
        if self.selected is not None and self.selected.kind == dr.HLINE:
            self.selected.points = [(self.selected.points[0][0], price)]
            self._changed()

    def copy_shape(self) -> bool:
        """選んでいる図形を、少し下にずらして複製する。"""
        if self.selected is None:
            return False
        y0, y1 = self.price.viewRange()[1]
        gap = (y1 - y0) * 0.04
        shape = replace(self.selected, points=[(d, p - gap) for d, p in self.selected.points])
        if shape.kind == dr.VLINE:  # 縦の線は下にずらしても重なるので、横にずらす
            i = shape.positions(self.data.dates)[0][0]
            shape.points = [(self.data.dates[i - 5 if i >= 5 else min(i + 5, len(self.data) - 1)], shape.points[0][1])]
        self.shapes.append(shape)
        self._select(shape)
        self._changed()
        return True

    def delete_shape(self) -> bool:
        if self.selected is None:
            return False
        self.shapes = [s for s in self.shapes if s is not self.selected]
        self._select(None)
        self._changed()
        return True

    def clear_shapes(self) -> None:
        self.shapes = []
        self._select(None)
        self._changed()

    def release(self) -> bool:
        """描画の道具、選んだ範囲、縦の線、図形の選択をすべて解除する。何もなければ False。"""
        found = bool(self.tool or self.selection or self.pinned or self.selected)
        if self._sweeping:              # ドラッグの途中。指を離すまでの動きは使わない
            self._drag_off, self.draft = True, None
        if self._drag is not None:      # 動かしかけの図形は、元の位置に戻す
            shape = self._drag[0]
            n = next((i for i, s in enumerate(self.shapes) if s is shape), None)
            if n is not None and n < len(self._before):
                shape.points = list(self._before[n].points)
                self._draw_shapes()
        self._drag = None
        if self.tool:
            self.set_tool("")
        self.clear_selection()
        if self.selected is not None:
            self._select(None)
        self.pinned = None
        if self.data:
            self._show_pin()
        return found

    def _pixels(self, x: float, y: float) -> tuple:
        p = self.price.getViewBox().mapFromView(QtCore.QPointF(x, y))
        return p.x(), p.y()

    def sketch(self, shape: dr.Shape) -> dr.Sketch:
        rect = self.price.getViewBox().rect()
        return dr.sketch(shape, shape.positions(self.data.dates), self._pixels,
                         (rect.width(), rect.height()), lambda v: format_price(v, self.decimals))

    def handles(self, shape: dr.Shape) -> list:
        """選んだ図形の、つかめる点の画面上の位置。"""
        return [self._pixels(*p) for p in shape.positions(self.data.dates)]

    def _shape_at(self, at: QtCore.QPointF) -> Optional[dr.Shape]:
        """クリックした所に一番近い図形。離れていれば None。"""
        x, y = self._pixels(at.x(), at.y())
        best, near = None, GRAB + 1e-9
        for s in self.shown_shapes:
            d = dr.distance(self.sketch(s), x, y, s.size) - (0 if s.kind in dr.WRITTEN else s.width / 2)
            if d <= near:
                best, near = s, d
        return best

    def _point(self, at: QtCore.QPointF) -> tuple:
        i = max(0, min(len(self.data) - 1, int(round(at.x()))))
        price = float(at.y())
        if self.magnet:
            ends = [float(self.data.high[i]), float(self.data.low[i])]
            gaps = [abs(self._pixels(i, v)[1] - self._pixels(i, price)[1]) for v in ends]
            if min(gaps) <= MAGNET:
                price = ends[int(np.argmin(gaps))]
        return self.data.dates[i], price

    def _second_point(self, kind: str, first: tuple, at: QtCore.QPointF) -> tuple:
        """2点目。Shift を押している間、線は15度刻み、箱は縦横が同じ長さになる。"""
        if not self.price.getViewBox().shift:
            return self._point(at)
        i0 = bisect.bisect_left(self.data.dates, first[0])
        x0, y0 = self._pixels(i0, first[1])
        x, y = self._pixels(at.x(), at.y())
        angle = math.radians(15) * round(math.atan2(y - y0, x - x0) / math.radians(15))
        if kind not in dr.BOXES and abs(math.cos(angle)) < 1e-6:
            return first[0], float(at.y())
        i = max(0, min(len(self.data) - 1, int(round(at.x()))))
        dx = self._pixels(i, first[1])[0] - x0
        y = y0 + (math.copysign(dx, y - y0) if kind in dr.BOXES else dx * math.tan(angle))
        return self.data.dates[i], float(self.price.getViewBox().mapToView(QtCore.QPointF(x0, y)).y())

    def _new_shape(self, kind: str, points: list) -> dr.Shape:
        if kind == dr.CHANNEL:
            points = points + [self._channel_point(points)]
        shape = dr.Shape(kind, points, **self.style)
        if kind == dr.ICON:
            shape.text = self.icon
        return shape

    def _channel_point(self, points: list) -> tuple:
        """平行線の2本目が通る点。間にある足の高値か安値の、線から遠いほうに合わせる。"""
        (i0, p0), (i1, p1) = sorted(dr.Shape(dr.LINE, points).positions(self.data.dates))
        x = np.arange(i0, i1 + 1)
        line = p0 + (p1 - p0) * (x - i0) / max(i1 - i0, 1)
        above = (self.data.high[i0:i1 + 1] - line).max()
        below = (line - self.data.low[i0:i1 + 1]).max()
        gap = float(above if above >= below else -below) or abs(p0) * 0.02
        return points[0][0], points[0][1] + gap

    def _clicked(self, main: bool, at: QtCore.QPointF) -> None:
        self.setFocus()
        if self.tool:
            if main and self.data and self.tool in dr.ONE_POINT:
                self._add_shape([self._point(at)])
            return  # 他の図形はドラッグで描く
        self._select(self._shape_at(at) if main and self.data else None)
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
        if self.pinned is None or not self.data or is_hourly(self.pinned) != self.data.hourly:
            return None
        i = bisect.bisect_left(self.data.dates, self.pinned)
        return i if i < len(self.data) and self.data.dates[i] == self.pinned else None

    def _show_pin(self) -> None:
        i = self.pinned_index
        for pane in self.panes:
            pane.pin.setVisible(i is not None)
            if i is not None:
                pane.pin.setPos(i)
        self._refresh_info()

    def _refresh_info(self) -> None:
        """上に数値を出す足を決める。見えている縦の線、カーソルの足、最新の足の順。"""
        i = self.pinned_index
        x0, x1 = self.price.viewRange()[0]
        if i is None or not x0 <= i <= x1:
            i = self._hover
        self._show_info(len(self.data) - 1 if i is None else i)

    def _swept(self, main: bool, start, now, first: bool, last: bool) -> None:
        if not self.data:
            return
        self._sweeping = not last
        if first:
            self._drag_off = False
        if self._drag_off:
            return
        if self.tool:
            if main:
                self._sweep_tool(start, now, last)
            return
        if first:
            self._drag = self._grab(start) if main else None
        if self._drag is None:
            self.select_range(start.x(), now.x())
            return
        self._move_shape(start, now)
        if last:
            self._drag = None
            self._changed()

    def _sweep_tool(self, start, now, last: bool) -> None:
        if self.tool in dr.ONE_POINT:
            points = [self._point(now)]
        else:
            a = self._point(start)
            points = [a, self._second_point(self.tool, a, now)]
        if last:
            self.draft = None
            if len(points) == 1 or points[0] != points[1]:
                self._add_shape(points)
            return
        self.draft = self._new_shape(self.tool, points) if self.tool != dr.TEXT else None
        self._draw_shapes()

    def _grab(self, at: QtCore.QPointF) -> Optional[tuple]:
        """選んでいる図形の上でドラッグを始めたか。端の近くならその端だけを動かす。"""
        s = self.selected
        if s is None:
            return None
        x, y = self._pixels(at.x(), at.y())
        spots, end = s.positions(self.data.dates), None
        if s.kind not in dr.ONE_POINT:
            gaps = [math.hypot(a - x, b - y) for a, b in self.handles(s)]
            if min(gaps) <= 2 * GRAB:
                end = int(np.argmin(gaps))
        if end is None and self._shape_at(at) is not s:
            return None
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
        if end is not None:
            points[end] = self._point(QtCore.QPointF(spots[end][0] + dx, points[end][1]))
        shape.points = points
        self._draw_shapes()

    def _add_shape(self, points: list) -> None:
        shape = self._new_shape(self.tool, points)
        if shape.kind == dr.TEXT:
            shape.text = self.ask_text("")
            if not shape.text.strip():
                return
        self.shapes.append(shape)
        if self.keep_tool:
            self._draw_shapes()
        else:
            self.set_tool("")  # 1つ描いたら選択に戻る
            self._select(shape)
        self._changed()

    def _draw_shapes(self) -> None:
        if self._layer is not None:
            self._layer.update()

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

    def show_hint(self, points: list, lines: list, name: str = "", note: str = "") -> None:
        """分析で見つけた形 (折れ線) と補助線 (点線) を、明るい色で目立たせる。前の線は消す。note は名札の下に添える HTML。"""
        self.clear_hint()
        where = [x for x, _ in points] or [x for line in lines for x, _ in line]
        if not where:
            return
        left, right = min(where), max(where)
        self._reveal(left, right)
        glow = QtGui.QColor(HINT_GLOW)
        glow.setAlpha(95)
        band = pg.LinearRegionItem((min(left, math.ceil(left) - 0.5), max(right, math.floor(right) + 0.5)),
                                   movable=False, brush=pg.mkBrush(glow), pen=pg.mkPen(None))
        self._add_hint(band, -15)
        under = QtGui.QColor(HINT_GLOW)
        under.setAlpha(230)
        dash = QtCore.Qt.PenStyle.DashLine
        for pts, pen, wide in [(points, pg.mkPen(HINT_COLOR, width=4), 12)] + [
                (line, pg.mkPen(HINT_COLOR, width=3, style=dash), 9) for line in lines]:
            if not pts:
                continue
            x, y = zip(*pts)
            for p, z in ((pg.mkPen(under, width=wide), 20), (pen, 21)):  # 黄色い太線の上に濃い線を重ねる
                one = len(pts) == 1
                self._add_hint(pg.PlotDataItem(x, y, pen=p, symbol="o" if one else None, symbolSize=24,
                                               symbolPen=p, symbolBrush=None), z)
        if name:
            middle = (left + right) / 2
            (x0, x1), (bottom, top) = self.price.viewRange()
            if note:  # 名札の下に、白地で定義を添える。長いので折り返し、画面の端では内側に寄せる
                # 上の端には選んだ本数の札が出るので、重ならないように下の端に置く
                label = pg.TextItem(
                    html=f"<div style='background:{HINT_COLOR}; color:white;'>{name}</div><div>{note}</div>",
                    fill=pg.mkBrush("#ffffff"), border=pg.mkPen(HINT_COLOR),
                    anchor=(min(1.0, max(0.0, (middle - x0) / (x1 - x0))), 1))
                label.setTextWidth(260)
            else:
                label = pg.TextItem(name, color="w", fill=pg.mkBrush(HINT_COLOR), anchor=(0.5, 0))
            label.setPos(middle, bottom if note else top)
            self._add_hint(label, 22)

    def _add_hint(self, item, z: int) -> None:
        item.setZValue(z)
        self.price.addItem(item, ignoreBounds=True)
        self.hints.append(item)

    def _reveal(self, left: float, right: float) -> None:
        """left から right までが見えるように、必要なだけ表示を動かす。"""
        x0, x1 = self.price.viewRange()[0]
        if left < x0 or right > x1:
            width = max(x1 - x0, (right - left) * 1.2)
            middle = (left + right) / 2
            self.price.setXRange(middle - width / 2, middle + width / 2, padding=0)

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
        return (f"{last - first + 1:,}本（{full(self.data.dates[first])}"
                f" 〜 {full(self.data.dates[last])}）")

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
        self._place_advice()
        self._place_selection_label()
        if self.pinned is not None:  # 縦の線が画面から出入りすると、数値を出す足が変わる
            self._refresh_info()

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
        self.time_moved.emit()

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
                if self.advice_ranges and x1 > len(self.data):  # 右に描いたレンジが切れないようにする
                    pad = (r[1] - r[0]) * 0.05
                    r = (min(r[0], *(a[0] - pad for a in self.advice_ranges)),
                         max(r[1], *(a[1] + pad for a in self.advice_ranges)))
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
        self._hover = i if hit else None
        self._refresh_info()

    def _show_info(self, i: int) -> None:
        d = self.data
        assert d is not None

        def price(v: float) -> str:
            return format_price(v, self.decimals)

        def colored(color: str, text: str) -> str:
            return f"<span style='color:{color}'>{text}</span>"

        parts = [f"<b>{day_name(d, i, self.hidden)}</b>"
                 + ("" if self.hidden else f"（{'月火水木金土日'[d.dates[i].weekday()]}）"),
                 f"始 {price(d.open[i])}", f"高 {price(d.high[i])}",
                 f"安 {price(d.low[i])}", f"終 <b>{price(d.close[i])}</b>"]
        if i and d.close[i - 1]:
            diff = d.close[i] - d.close[i - 1]
            color = UP if diff > 0 else DOWN if diff < 0 else "#888888"
            parts.append(colored(color, f"{'前の足との差' if d.hourly else '前日比'} {diff:+,.{self.decimals}f}"
                                        f"（{diff / d.close[i - 1]:+.2%}）"))
        if d.volume.any():
            parts.append(f"出来高 {d.volume[i]:,.0f}")

        def named(indicator, values, number) -> str:
            """「転換線 3,449.0  基準線 3,445.5」のように、線の名前と色を付けて並べる。"""
            one = len(indicator.spec.lines) == 1
            return "&nbsp; ".join(
                colored(c, ("" if one else f"{line.label} ") + number(y[i]))
                for line, c, y in zip(indicator.spec.lines, indicator.colors, values)
                if one or np.isfinite(y[i]))  # 遅行スパンの最新のように、まだない値は出さない

        legend, rows = [], []
        for indicator, values in zip(self.indicators, self.values):
            if indicator.spec.place != ind.OVERLAY:
                continue
            if indicator.key == "zigzag":
                legend.append(colored(indicator.colors[0], f"{indicator.title}：" + self._turn_text(indicator, i)))
            elif len(indicator.spec.lines) == 1:
                legend.append(colored(indicator.colors[0], f"{indicator.title}：")
                              + named(indicator, values, lambda v: price(v) if np.isfinite(v) else "-"))
            else:  # 線が何本もあるインジケータは、1行ずつ使う
                rows.append(f"<b>{indicator.title}</b>&nbsp; " + named(indicator, values, price))
        for pane in self.panes[1:]:
            values = self.values[next(n for n, x in enumerate(self.indicators) if x is pane.indicator)]
            if pane.indicator.key == "volume":
                text = f"出来高 {d.volume[i]:,.0f}"
            else:
                text = f"<b>{pane.indicator.title}</b>&nbsp; " + named(
                    pane.indicator, values, lambda v: f"{v:,.2f}" if np.isfinite(v) else "-")
            pane.label.setHtml(f"<span style='color:#444444'>{text}</span>")
        gap = "&nbsp;&nbsp; "
        # カーソルの位置で行数が変わるとチャートの高さが動くので、行数はインジケータの数だけで決める
        self.info.setText("<br>".join([gap.join(parts), gap.join(legend) or "&nbsp;", *rows]))
