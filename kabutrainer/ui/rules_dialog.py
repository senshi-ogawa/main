"""取引ルールのページ。自由記述と、選択肢を組み合わせる条件式。"""
from __future__ import annotations

import copy

from PySide6 import QtCore, QtWidgets

from ..rules import KINDS, MAX_DAYS, OPERANDS, OPS, Rule, Rulebook


class Operand(QtWidgets.QWidget):
    """比べるものと、その日数や数値。"""

    def __init__(self, initial: str, choices: dict = OPERANDS) -> None:
        super().__init__()
        self.choices = choices
        self.kind = QtWidgets.QComboBox()
        for key, (label, _unit, _default) in choices.items():
            self.kind.addItem(label, key)
        self.number = QtWidgets.QDoubleSpinBox()
        self.number.setDecimals(2)
        layout = QtWidgets.QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.kind, 1)
        layout.addWidget(self.number)
        self.kind.currentIndexChanged.connect(lambda _: self._changed())
        self.kind.setCurrentIndex(self.kind.findData(initial))
        self._changed()

    def _changed(self) -> None:
        _label, unit, default = self.choices[self.kind.currentData()]
        self.number.setVisible(bool(unit))
        self.number.setDecimals(0 if unit == "日" else 2)
        self.number.setRange(*((1, MAX_DAYS) if unit == "日" else (-1e9, 1e9)))
        self.number.setSuffix(" 日" if unit == "日" else "")
        self.number.setValue(default)

    def value(self):
        key = self.kind.currentData()
        return key, self.number.value() if self.choices[key][1] else 0

    def load(self, key: str, n: float) -> None:
        self.kind.setCurrentIndex(self.kind.findData(key))
        self._changed()
        if self.choices[key][1]:
            self.number.setValue(n)


class RulesDialog(QtWidgets.QDialog):
    def __init__(self, book: Rulebook, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("取引ルール")
        self.resize(640, 620)
        self.rules = copy.deepcopy(book.rules)
        self.edit = QtWidgets.QPlainTextEdit(book.text)
        self.edit.setPlaceholderText("自分との約束を自由に書きます（例：決算前は新規に買わない）")

        self.list = QtWidgets.QListWidget()
        for rule in self.rules:
            self._add_item(rule)
        self.list.itemChanged.connect(self._toggle)

        self.kind = QtWidgets.QComboBox()
        for key, (label, _cond) in KINDS.items():
            self.kind.addItem(label, key)
        self.left = Operand("close")
        self.right = Operand("sma")
        self.op = QtWidgets.QComboBox()
        for key, label in OPS.items():
            self.op.addItem(label, key)
        self.percent = QtWidgets.QDoubleSpinBox()
        self.percent.setRange(1, 100)
        self.percent.setValue(30)
        self.percent.setSuffix(" %")
        self.condition = QtWidgets.QWidget()
        cond = QtWidgets.QFormLayout(self.condition)
        cond.setContentsMargins(0, 0, 0, 0)
        cond.addRow("比べるもの", self.left)
        cond.addRow("比べる相手", self.right)
        cond.addRow("比べ方", self.op)
        self.kind.currentIndexChanged.connect(lambda _: self._kind_changed())
        self._kind_changed()

        add = QtWidgets.QPushButton("このルールを追加")
        add.clicked.connect(self.add_rule)
        remove = QtWidgets.QPushButton("選んだルールを削除")
        remove.clicked.connect(self.remove_rule)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Save
            | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("キャンセル")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        for b in (add, remove):
            b.setAutoDefault(False)

        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel("<b>自由記述のルール</b>（AIの評価で比べます）"))
        layout.addWidget(self.edit, 1)
        layout.addWidget(QtWidgets.QLabel("<b>条件式のルール</b>（アプリが自動で確認します。チェックを外すと休み）"))
        layout.addWidget(self.list, 1)
        layout.addWidget(remove)
        layout.addWidget(self.kind)
        layout.addWidget(self.condition)
        layout.addWidget(self.percent)
        layout.addWidget(add)
        layout.addWidget(buttons)

    @property
    def text(self) -> str:
        return self.edit.toPlainText()

    def _kind_changed(self) -> None:
        uses_condition = KINDS[self.kind.currentData()][1]
        self.condition.setVisible(uses_condition)
        self.percent.setVisible(not uses_condition)

    def _add_item(self, rule: Rule) -> None:
        item = QtWidgets.QListWidgetItem(rule.text)
        item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
        item.setCheckState(QtCore.Qt.CheckState.Checked if rule.enabled
                           else QtCore.Qt.CheckState.Unchecked)
        item.setToolTip(rule.text)
        self.list.addItem(item)

    def _toggle(self, item: QtWidgets.QListWidgetItem) -> None:
        self.rules[self.list.row(item)].enabled = item.checkState() == QtCore.Qt.CheckState.Checked

    def add_rule(self) -> None:
        kind = self.kind.currentData()
        if kind == "max_buy":
            rule = Rule(kind, right_n=self.percent.value())
        else:
            left, left_n = self.left.value()
            right, right_n = self.right.value()
            rule = Rule(kind, left, left_n, self.op.currentData(), right, right_n)
        self.rules.append(rule)
        self._add_item(rule)

    def remove_rule(self) -> None:
        row = self.list.currentRow()
        if row >= 0:
            del self.rules[row]
            self.list.takeItem(row)
