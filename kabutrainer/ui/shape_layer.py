"""図形をチャートに重ねて描く層。矢印の先や文字が拡大縮小で歪まないよう、画面上の位置で描く。"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from .. import drawings as dr

PEN_STYLES = {"solid": QtCore.Qt.PenStyle.SolidLine, "dash": QtCore.Qt.PenStyle.DashLine,
              "dot": QtCore.Qt.PenStyle.DotLine, "dashdot": QtCore.Qt.PenStyle.DashDotLine,
              "dashdotdot": QtCore.Qt.PenStyle.DashDotDotLine}
HANDLE = 10


def see_through(color: str, clear: float) -> QtGui.QColor:
    c = QtGui.QColor(color)
    c.setAlphaF(1 - clear / 100)
    return c


def polygon(points) -> QtGui.QPolygonF:
    return QtGui.QPolygonF([QtCore.QPointF(*p) for p in points])


def paint_shape(painter: QtGui.QPainter, shape: dr.Shape, drawn: dr.Sketch, size: tuple = ()) -> None:
    """size は画面の幅と高さ。渡すと、数値の文字が切れないよう中に収める。"""
    color = see_through(shape.color, shape.clear)
    fill = see_through(shape.fill, shape.fill_clear) if shape.fill else None
    if shape.kind == dr.ICON:
        fill = color if shape.look == "solid" else fill if shape.look == "both" else None
    if drawn.area and fill is not None:
        painter.setPen(QtCore.Qt.PenStyle.NoPen)
        painter.setBrush(fill)
        painter.drawPolygon(polygon(drawn.area))
    painter.setPen(QtGui.QPen(color, shape.width, PEN_STYLES[shape.dash], QtCore.Qt.PenCapStyle.FlatCap,
                              QtCore.Qt.PenJoinStyle.MiterJoin))
    painter.setBrush(QtCore.Qt.BrushStyle.NoBrush)
    for line in drawn.lines:
        if len(line) > 2 and line[0] == line[-1]:
            painter.drawPolygon(polygon(line[:-1]))
        else:
            painter.drawPolyline(polygon(line))
    painter.setPen(QtCore.Qt.PenStyle.NoPen)
    painter.setBrush(color)
    for head in drawn.heads:
        painter.drawPolygon(polygon(head))
    painter.setPen(color)
    font = painter.font()
    for items, letter in ((drawn.labels, 11), (drawn.texts, shape.size)):
        font.setPixelSize(letter)
        painter.setFont(font)
        for x, y, text in items:
            if items is drawn.labels:
                _label(painter, x, y, text, size, color)
            else:
                painter.drawText(QtCore.QRectF(x, y, 4000, 4000), 0, text)


def _label(painter: QtGui.QPainter, x: float, y: float, text: str, size: tuple, color: QtGui.QColor) -> None:
    box = painter.fontMetrics().boundingRect(text)
    w, h = box.width() + 4, painter.fontMetrics().height()
    if size and -w < x < size[0] + w and -h < y < size[1] + h:   # 画面から大きく外れた図形の文字は出さない
        x, y = max(0, min(x, size[0] - w)), max(h, min(y, size[1] - 3))
    painter.fillRect(QtCore.QRectF(x - 1, y - h + 3, w, h), QtGui.QColor(255, 255, 255, 190))
    painter.setPen(color)
    painter.drawText(QtCore.QPointF(x, y), text)


class ShapeLayer(QtWidgets.QGraphicsObject):
    """チャート本体の表示枠の子になり、枠と同じ大きさで図形を描く。"""

    def __init__(self, chart, box) -> None:
        super().__init__(box)
        self.chart = chart
        self.box = box
        self.setZValue(5)
        self.setAcceptedMouseButtons(QtCore.Qt.MouseButton.NoButton)
        box.sigRangeChanged.connect(lambda *_: self.update())
        box.sigResized.connect(lambda *_: self._resized())

    def _resized(self) -> None:
        self.prepareGeometryChange()
        self.update()

    def boundingRect(self) -> QtCore.QRectF:
        return self.box.rect()

    def paint(self, painter, option, widget=None) -> None:
        chart = self.chart
        if not chart.data:
            return
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
        painter.setClipRect(self.boundingRect())
        for shape in chart.shown_shapes + ([chart.draft] if chart.draft else []):
            painter.save()
            paint_shape(painter, shape, chart.sketch(shape),
                        (self.boundingRect().width(), self.boundingRect().height()))
            painter.restore()
        if chart.selected is not None:
            painter.setPen(QtGui.QPen(QtGui.QColor(chart.selected.color), 2))
            painter.setBrush(QtGui.QColor("white"))
            for x, y in chart.handles(chart.selected):
                painter.drawRect(QtCore.QRectF(x - HANDLE / 2, y - HANDLE / 2, HANDLE, HANDLE))
