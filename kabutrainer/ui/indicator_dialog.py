"""指標の数値・色・太さを変える画面。OK を押すまで元の設定は変えない。"""
from __future__ import annotations

import copy
from typing import List

from PySide6 import QtGui, QtWidgets

from .. import indicators as ind


class IndicatorDialog(QtWidgets.QDialog):
    def __init__(self, items: List[ind.Indicator], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("指標の設定")
        self.resize(640, 420)
        self.items = copy.deepcopy(items)

        self.list = QtWidgets.QListWidget()
        self.list.currentRowChanged.connect(self._show)
        remove = QtWidgets.QPushButton("この指標を削除")
        remove.clicked.connect(self.remove_current)
        left = QtWidgets.QVBoxLayout()
        left.addWidget(self.list)
        left.addWidget(remove)

        self.form_box = QtWidgets.QScrollArea()
        self.form_box.setWidgetResizable(True)
        body = QtWidgets.QHBoxLayout()
        body.addLayout(left, 1)
        body.addWidget(self.form_box, 2)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(body)
        layout.addWidget(buttons)
        self._fill(0)

    def _fill(self, row: int) -> None:
        self.list.clear()
        self.list.addItems([i.title for i in self.items])
        self.list.setCurrentRow(min(row, len(self.items) - 1))

    def remove_current(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self.items):
            del self.items[row]
            self._fill(row)

    def _show(self, row: int) -> None:
        page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(page)
        if 0 <= row < len(self.items):
            item = self.items[row]
            for p in item.spec.params:
                box = QtWidgets.QDoubleSpinBox()
                box.setDecimals(p.decimals)
                box.setRange(p.minimum, p.maximum)
                box.setSingleStep(10 ** -p.decimals)
                box.setValue(item.params[p.key])
                box.valueChanged.connect(lambda v, k=p.key, i=item: self._set_param(i, k, v))
                form.addRow(p.label, box)
            for n, line in enumerate(item.spec.lines):
                color = QtWidgets.QPushButton()
                self._paint(color, item.colors[n])
                color.clicked.connect(lambda _=False, i=item, n=n, b=color: self._pick(i, n, b))
                form.addRow(f"{line.label}の色", color)
                if line.style != "bars":
                    width = QtWidgets.QDoubleSpinBox()
                    width.setDecimals(1)
                    width.setRange(0.5, 8.0)
                    width.setSingleStep(0.5)
                    width.setValue(item.widths[n])
                    width.valueChanged.connect(lambda v, i=item, n=n: i.widths.__setitem__(n, v))
                    form.addRow(f"{line.label}の太さ", width)
        self.form_box.setWidget(page)

    def _set_param(self, item: ind.Indicator, key: str, value: float) -> None:
        item.params[key] = value
        current = self.list.currentItem()
        if current:
            current.setText(item.title)

    @staticmethod
    def _paint(button: QtWidgets.QPushButton, color: str) -> None:
        pix = QtGui.QPixmap(36, 14)
        pix.fill(QtGui.QColor(color))
        button.setIcon(QtGui.QIcon(pix))
        button.setIconSize(pix.size())

    def _pick(self, item: ind.Indicator, n: int, button) -> None:
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(item.colors[n]), self)
        if color.isValid():
            item.colors[n] = color.name()
            self._paint(button, color.name())
