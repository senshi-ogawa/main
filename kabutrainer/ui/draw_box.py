"""「描画」タブを開いている間だけチャートの上に出る、描画の道具の箱。

上に道具、下に色や線種などの設定を並べる。設定は、選んだ道具や図形に関係するものだけを出す。
"""
from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

from .. import drawings as dr
from .floating_box import FloatingBox
from .shape_layer import PEN_STYLES, paint_shape
from . import fonts

ICON_SIZE = QtCore.QSize(34, 24)
ICON_COLUMNS = 10
COLUMNS = 6
DEFAULTS = dr.Shape(dr.LINE, [])


def tool_icon(tool: str) -> QtGui.QIcon:
    """道具の形を表す小さな絵。チャートに描くのと同じ方法で描く。"""
    w, h = ICON_SIZE.width(), ICON_SIZE.height()
    pix = QtGui.QPixmap(w * 2, h * 2)
    pix.setDevicePixelRatio(2)
    pix.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pix)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    if not tool:  # 選択の矢印
        p.setBrush(QtGui.QColor("#222222"))
        p.drawPolygon(QtGui.QPolygonF([QtCore.QPointF(*q) for q in ((12, 3), (12, 21), (17, 16.5), (24, 16))]))
    else:
        points = {dr.HLINE: [(0, 12)], dr.VLINE: [(17, 0)], dr.TEXT: [(9, 1)], dr.ICON: [(17, 12)],
                  dr.CHANNEL: [(5, 15), (29, 5), (5, 22)], dr.FIB: [(5, 21), (29, 3)],
                  dr.FIB_TIME: [(4, 3), (8, 3)], dr.FIB_ARC: [(6, 22), (17, 2)], dr.FIB_FAN: [(4, 21), (29, 3)],
                  dr.GANN: [(4, 21), (17, 8)]}.get(tool, [(6, 20), (28, 4)])
        shape = dr.Shape(tool, [], "#222222", 1.6, head_length=9, head_width=8, size=20,
                         text="A" if tool == dr.TEXT else "⚑", levels=3)
        if tool == dr.MEASURE:
            shape.kind, shape.head_at, shape.head_length, shape.head_width = dr.ARROW, "both", 6, 6
        drawn = dr.sketch(shape, points, lambda x, y: (x, y), (w, h))
        drawn.labels = []
        paint_shape(p, shape, drawn)
    p.end()
    return QtGui.QIcon(pix)


def shape_icon(name: str) -> QtGui.QIcon:
    """アイコンの種類を選ぶボタンの絵。"""
    pix = QtGui.QPixmap(40, 40)
    pix.setDevicePixelRatio(2)
    pix.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pix)
    p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing)
    shape = dr.Shape(dr.ICON, [], "#222222", size=16, text=name)
    paint_shape(p, shape, dr.sketch(shape, [(10, 10)], lambda x, y: (x, y), (20, 20)))
    p.end()
    return QtGui.QIcon(pix)


def dash_icon(dash: str) -> QtGui.QIcon:
    pix = QtGui.QPixmap(96, 24)
    pix.setDevicePixelRatio(2)
    pix.fill(QtCore.Qt.GlobalColor.transparent)
    p = QtGui.QPainter(pix)
    p.setPen(QtGui.QPen(QtGui.QColor("#222222"), 2, PEN_STYLES[dash], QtCore.Qt.PenCapStyle.FlatCap))
    p.drawLine(0, 6, 48, 6)
    p.end()
    return QtGui.QIcon(pix)


class DrawBox(FloatingBox):
    tool_chosen = QtCore.Signal(str)
    style_changed = QtCore.Signal(str, object, bool)   # 項目, 値, 決まったか (つまみの途中は False)
    icon_chosen = QtCore.Signal(str)
    resized = QtCore.Signal()

    def __init__(self, parent: QtWidgets.QWidget) -> None:
        super().__init__(parent, "drawing", "描画")
        self._loading = False
        self.colors = {"color": dr.DEFAULT_COLOR, "fill": ""}
        grid = QtWidgets.QGridLayout()
        grid.setSpacing(4)
        self.tools = {}
        for n, (tool, text) in enumerate({"": "選択", **dr.KINDS}.items()):
            button = QtWidgets.QToolButton()
            button.setText(text)
            button.setToolTip(dr.HINTS.get(tool, text))
            button.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextUnderIcon)
            button.setIcon(tool_icon(tool))
            button.setIconSize(ICON_SIZE)
            button.setFixedSize(74, 46)
            button.setCheckable(True)
            button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            button.setStyleSheet(
                "QToolButton { background:white; color:black; border:1px solid #aaa; border-radius:6px; font-size:11px; }"
                "QToolButton:hover { background:#dbeafe; border-color:#1f6fc4; }"
                "QToolButton:checked { background:#bcd7fb; border-color:#1f6fc4; }")
            button.clicked.connect(lambda _=False, t=tool: self.tool_chosen.emit(t))
            grid.addWidget(button, n // COLUMNS, n % COLUMNS)
            self.tools[tool] = button

        self.rows = {}
        rows = QtWidgets.QVBoxLayout()
        rows.setSpacing(2)
        self.color, self.fill_color = self._button("色"), self._button("色")
        self.width_spin = self._number("width", 0.5, dr.MAX_WIDTH, 0.5)
        self.dash = self._choice("dash", dr.DASHES)
        for i, dash in enumerate(dr.DASHES):
            self.dash.setItemIcon(i, dash_icon(dash))
        self.dash.setIconSize(QtCore.QSize(48, 12))
        self.clear_slider, self.clear_text = self._slider("clear")
        self._row(rows, "line", "線", self.color, "太さ", self.width_spin, self.dash)
        self._row(rows, "clear", "透過率", self.clear_slider, self.clear_text)
        self.head_at = self._choice("head_at", dr.HEADS)
        self.head_length = self._number("head_length", 2, dr.MAX_HEAD, 2)
        self.head_width = self._number("head_width", 2, dr.MAX_HEAD, 2)
        self._row(rows, "head", "矢印の先", self.head_at, "長さ", self.head_length, "幅", self.head_width)
        self.filled = QtWidgets.QCheckBox("塗る")
        self.filled.toggled.connect(self._fill_toggled)
        self.fill_slider, self.fill_text = self._slider("fill_clear")
        self._row(rows, "fill", "枠の中", self.filled, self.fill_color, "透過率", self.fill_slider, self.fill_text)
        self.extend = self._choice("extend", dr.EXTENDS)
        self._row(rows, "extend", "延長", self.extend)
        self.levels = self._choice("levels", {n: f"{n}本" for n in dr.FIB_LEVELS})
        self._row(rows, "levels", "線の数", self.levels)
        self.icons = {}
        palette = QtWidgets.QWidget()
        cells = QtWidgets.QGridLayout(palette)
        cells.setContentsMargins(0, 0, 0, 0)
        cells.setSpacing(3)
        for n, (name, (text, _)) in enumerate(dr.ICONS.items()):
            button = QtWidgets.QToolButton()
            button.setIcon(shape_icon(name))
            button.setIconSize(QtCore.QSize(20, 20))
            button.setFixedSize(34, 30)
            button.setToolTip(text)
            button.setCheckable(True)
            button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            button.setStyleSheet(
                "QToolButton { background:white; border:1px solid #aaa; border-radius:5px; }"
                "QToolButton:hover { background:#dbeafe; border-color:#1f6fc4; }"
                "QToolButton:checked { background:#bcd7fb; border:2px solid #1f6fc4; }")
            button.clicked.connect(lambda _=False, i=name: self.icon_chosen.emit(i))
            cells.addWidget(button, n // ICON_COLUMNS, n % ICON_COLUMNS)
            self.icons[name] = button
        self._row(rows, "icon", "種類", palette)
        self.look = self._choice("look", dr.LOOKS)
        self._row(rows, "look", "塗り方", self.look)
        self.size_spin = self._number("size", 8, 200, 4)
        self.edit_text = self._button("文字を変える")
        self._row(rows, "size", "大きさ", self.size_spin, self.edit_text)
        self.price = QtWidgets.QDoubleSpinBox()
        self.price.setRange(0, 1e9)
        self.price.setDecimals(3)
        self.price.setKeyboardTracking(False)
        self._row(rows, "price", "価格", self.price)

        self.magnet = QtWidgets.QCheckBox("高値・安値に吸着")
        self.keep = QtWidgets.QCheckBox("続けて描く")
        options = QtWidgets.QHBoxLayout()
        options.addWidget(self.magnet)
        options.addWidget(self.keep)
        options.addStretch(1)
        self.undo, self.copy = self._button("元に戻す"), self._button("複製")
        self.delete, self.clear = self._button("削除"), self._button("全消去")
        self.finish = self._button("描画を終える")
        actions = QtWidgets.QHBoxLayout()
        for button in (self.undo, self.copy, self.delete, self.clear, self.finish):
            actions.addWidget(button)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(10, 6, 10, 10)
        layout.addWidget(self.title)
        layout.addLayout(grid)
        layout.addLayout(rows)
        layout.addLayout(options)
        layout.addLayout(actions)

    # --- 部品 ---

    @staticmethod
    def _button(text: str) -> QtWidgets.QPushButton:
        b = QtWidgets.QPushButton(text)
        b.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        b.setAutoDefault(False)
        fonts.style(b,
            "QPushButton { background:white; color:black; border:1px solid #999; border-radius:6px;"
            "font-size:13px; padding:4px 10px; }"
            "QPushButton:hover { background:#dbeafe; border-color:#1f6fc4; }"
            "QPushButton:disabled { color:#aaa; }")
        return b

    def _row(self, rows: QtWidgets.QVBoxLayout, name: str, title: str, *parts) -> None:
        row = QtWidgets.QWidget()
        layout = QtWidgets.QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        for part in (title, *parts):
            if isinstance(part, str):
                label = QtWidgets.QLabel(part)
                fonts.style(label, "color:black; font-size:13px;")
                if part is title:
                    label.setMinimumWidth(56)
                part = label
            layout.addWidget(part)
        layout.addStretch(1)
        rows.addWidget(row)
        self.rows[name] = row

    def _send(self, name: str, value, done: bool = True) -> None:
        if not self._loading:
            self.style_changed.emit(name, value, done)

    def _number(self, name: str, low: float, high: float, step: float):
        whole = name == "size"
        spin = QtWidgets.QSpinBox() if whole else QtWidgets.QDoubleSpinBox()
        if not whole:
            spin.setDecimals(1)
        spin.setRange(low, high)
        spin.setSingleStep(step)
        spin.setKeyboardTracking(False)   # 打ち終わるまで反映しない
        spin.valueChanged.connect(lambda v: self._send(name, v))
        return spin

    def _choice(self, name: str, items: dict) -> QtWidgets.QComboBox:
        box = QtWidgets.QComboBox()
        for value, text in items.items():
            box.addItem(text, value)
        box.currentIndexChanged.connect(lambda i: self._send(name, box.itemData(i)))
        return box

    def _slider(self, name: str) -> tuple:
        slider = QtWidgets.QSlider(QtCore.Qt.Orientation.Horizontal)
        slider.setRange(0, 100)
        slider.setFixedWidth(150)
        text = QtWidgets.QLabel("0%")
        text.setMinimumWidth(40)
        fonts.style(text, "color:black; font-size:13px;")
        slider.valueChanged.connect(lambda v: text.setText(f"{v}%"))
        slider.valueChanged.connect(lambda v: self._send(name, v, not slider.isSliderDown()))
        slider.sliderReleased.connect(lambda: self._send(name, slider.value()))
        return slider, text

    def _fill_toggled(self, on: bool) -> None:
        self._send("fill", (self.colors["fill"] or self.colors["color"]) if on else "")

    # --- 表示 ---

    def show_tool(self, tool: str) -> None:
        for key, button in self.tools.items():
            button.setChecked(key == tool)

    def show_style(self, kind: str, style: dict, points: list, icon: str = "") -> None:
        """icon は選んでいるアイコンの種類。kind は選んだ道具か図形の種類。points は選んでいる図形の点で、道具なら空。"""
        self._loading = True
        try:
            def get(name):
                return style.get(name, getattr(DEFAULTS, name))

            self.colors["color"] = get("color")
            self.colors["fill"] = get("fill") or self.colors["fill"]
            self.color.setIcon(self._patch(get("color")))
            self.fill_color.setIcon(self._patch(get("fill") or "#ffffff"))
            self.fill_color.setEnabled(bool(get("fill")))
            self.filled.setChecked(bool(get("fill")))
            for name, spin in (("width", self.width_spin), ("head_length", self.head_length),
                               ("head_width", self.head_width), ("size", self.size_spin)):
                spin.setValue(get(name))
            for name, box in (("dash", self.dash), ("head_at", self.head_at),
                              ("extend", self.extend), ("levels", self.levels), ("look", self.look)):
                box.setCurrentIndex(box.findData(get(name)))
            if not self.clear_slider.isSliderDown():
                self.clear_slider.setValue(get("clear"))
            if not self.fill_slider.isSliderDown():
                self.fill_slider.setValue(get("fill_clear"))
            if points and kind == dr.HLINE:
                self.price.setValue(points[0][1])
        finally:
            self._loading = False
        for name, button in self.icons.items():
            button.setChecked(name == icon)
        written = kind in dr.WRITTEN
        look = get("look") if kind == dr.ICON else ""
        for name, wanted in (("line", True), ("clear", True), ("head", kind == dr.ARROW), ("fill", kind in dr.FILLED or look == "both"),
                             ("extend", kind in dr.EXTENDED), ("levels", kind == dr.FIB), ("size", written),
                             ("icon", kind == dr.ICON), ("look", kind == dr.ICON), ("price", kind == dr.HLINE and bool(points))):
            self.rows[name].setVisible(wanted)
        outlined = not written or look in ("outline", "both")
        self.width_spin.setEnabled(outlined)
        self.dash.setEnabled(outlined)
        self.edit_text.setVisible(kind == dr.TEXT and bool(points))
        self.layout().invalidate()
        self.layout().activate()
        self.adjustSize()
        self.resized.emit()

    @staticmethod
    def _patch(color: str) -> QtGui.QIcon:
        pix = QtGui.QPixmap(16, 16)
        pix.fill(QtGui.QColor(color))
        return QtGui.QIcon(pix)
