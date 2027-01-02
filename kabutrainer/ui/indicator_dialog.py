"""インジケータの数値・色・太さを変え、移動平均線を足し引きする画面。OK を押すまで元の設定は変えない。"""
from __future__ import annotations

import copy
from typing import List

from PySide6 import QtCore, QtGui, QtWidgets

from .. import indicators as ind


class IndicatorDialog(QtWidgets.QDialog):
    def __init__(self, items: List[ind.Indicator], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("インジケータの設定")
        self.resize(640, 420)
        self.items = copy.deepcopy(items)

        self.list = QtWidgets.QListWidget()
        self.list.currentRowChanged.connect(self._show)
        self.add = QtWidgets.QPushButton("移動平均線を追加")
        menu = QtWidgets.QMenu(self.add)
        for key in ind.AVERAGES:
            menu.addAction(ind.SPECS[key].label, lambda k=key: self.add_average(k))
        self.add.setMenu(menu)
        self.more = QtWidgets.QPushButton("ほかのインジケータを追加")
        menu = QtWidgets.QMenu(self.more)
        for name, _, keys in ind.GROUPS:
            for key in keys:
                if key not in ind.AVERAGES:
                    menu.addAction(f"{name}：{ind.SPECS[key].label}", lambda k=key: self.add_other(k))
        self.more.setMenu(menu)
        self.remove = QtWidgets.QPushButton()
        self.remove.clicked.connect(self.remove_current)
        self.count = QtWidgets.QLabel()
        for b in (self.add, self.more, self.remove):
            b.setAutoDefault(False)
        left = QtWidgets.QVBoxLayout()
        left.addWidget(self.list)
        left.addWidget(self.count)
        left.addWidget(self.add)
        left.addWidget(self.more)
        left.addWidget(self.remove)

        self.form_box = QtWidgets.QScrollArea()
        self.form_box.setWidgetResizable(True)
        body = QtWidgets.QHBoxLayout()
        body.addLayout(left, 1)
        body.addWidget(self.form_box, 2)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("キャンセル")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(body)
        layout.addWidget(buttons)
        self._fill(0)

    def _fill(self, row: int) -> None:
        self.list.clear()
        for item in self.items:
            self.list.addItem(QtWidgets.QListWidgetItem(self._icon(item.colors[0]), item.title))
        lines = len(ind.averages(self.items))
        self.count.setText(f"移動平均線：{lines}本（最大{ind.MAX_AVERAGES}本）")
        self.add.setEnabled(lines < ind.MAX_AVERAGES)
        self.list.setCurrentRow(min(row, len(self.items) - 1))

    def add_average(self, key: str) -> None:
        """今ある移動平均線のすぐ下に1本足して、選んだ状態にする。"""
        new = ind.new_average(self.items, key)
        if new is None:
            return
        row = max((n + 1 for n, i in enumerate(self.items) if i.key in ind.AVERAGES), default=0)
        self.items.insert(row, new)
        self._fill(row)

    def add_other(self, key: str) -> None:
        """移動平均線でないインジケータを最後に足す。σの違うバンドのように、同じインジケータを2つ出すこともできる。"""
        self.items.append(ind.Indicator.new(key))
        self._fill(len(self.items) - 1)

    def remove_current(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self.items):
            del self.items[row]
            self._fill(row)

    def _show(self, row: int) -> None:
        page = QtWidgets.QWidget()
        form = QtWidgets.QFormLayout(page)
        average = 0 <= row < len(self.items) and self.items[row].key in ind.AVERAGES
        self.remove.setText("この移動平均線を削除" if average else "このインジケータを削除")
        self.remove.setEnabled(0 <= row < len(self.items))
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
    def _icon(color: str) -> QtGui.QIcon:
        pix = QtGui.QPixmap(36, 14)
        pix.fill(QtGui.QColor(color))
        return QtGui.QIcon(pix)

    def _paint(self, button: QtWidgets.QPushButton, color: str) -> None:
        button.setIcon(self._icon(color))
        button.setIconSize(QtCore.QSize(36, 14))

    def _pick(self, item: ind.Indicator, n: int, button) -> None:
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(item.colors[n]), self)
        if color.isValid():
            item.colors[n] = color.name()
            self._paint(button, color.name())
            current = self.list.currentItem()
            if current and n == 0:
                current.setIcon(self._icon(color.name()))
