"""手法の型を作る画面。段階ごとに、合図、数、メモを決める。"""
from __future__ import annotations

import copy
from typing import List

from PySide6 import QtCore, QtWidgets

from ..rules import ALL_STEPS, METHOD_OPERANDS, OPS, STEPS, Method, Signal, Step
from .rules_dialog import Operand

HELP = ("最初に買う", "買いと同じ数まで売りを建てて、損を固定する", "売りを買いより多くする", "売りを全部買い戻す",
        "買いを足す", "買いを全部売る")


class StepRow(QtWidgets.QGroupBox):
    def __init__(self, number: int) -> None:
        super().__init__(f"{number}　{STEPS[number - 1]}（{HELP[number - 1]}）")
        self.number = number
        self.own = QtWidgets.QComboBox()
        self.own.addItem("自分で判断する", False)
        self.own.addItem("合図を決める", True)
        self.left, self.right = Operand("close", METHOD_OPERANDS), Operand("sma", METHOD_OPERANDS)
        for operand in (self.left, self.right):  # 横幅に収まるようにする
            operand.kind.setMinimumContentsLength(8)
            operand.kind.setSizeAdjustPolicy(
                QtWidgets.QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            operand.number.setFixedWidth(90)
        self.op = QtWidgets.QComboBox()
        for key, label in OPS.items():
            self.op.addItem(label, key)
        self.units = QtWidgets.QSpinBox()
        self.units.setRange(1, 1000)
        self.units.setSuffix(" 単元")
        self.note = QtWidgets.QLineEdit()
        self.note.setPlaceholderText("メモ（なぜそうするか、気をつけること）")
        self.condition = QtWidgets.QWidget()
        cond = QtWidgets.QHBoxLayout(self.condition)
        cond.setContentsMargins(0, 0, 0, 0)
        for widget, stretch in ((self.left, 3), (QtWidgets.QLabel("が"), 0), (self.right, 3), (self.op, 1)):
            cond.addWidget(widget, stretch)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(self.own)
        top.addWidget(QtWidgets.QLabel("全部") if number in ALL_STEPS else self.units)
        top.addWidget(self.note, 1)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top)
        layout.addWidget(self.condition)
        self.own.currentIndexChanged.connect(lambda _: self.condition.setVisible(self.own.currentData()))

    def load(self, step: Step) -> None:
        signal = step.signal or Signal()
        self.own.setCurrentIndex(1 if step.signal else 0)
        self.condition.setVisible(bool(step.signal))
        self.left.load(signal.left, signal.left_n)
        self.right.load(signal.right, signal.right_n)
        self.op.setCurrentIndex(self.op.findData(signal.op))
        self.units.setValue(step.units)
        self.note.setText(step.note)

    def value(self) -> Step:
        signal = Signal(*self.left.value(), self.op.currentData(), *self.right.value()) \
            if self.own.currentData() else None
        return Step(signal, self.units.value(), self.note.text().strip())


class MethodDialog(QtWidgets.QDialog):
    def __init__(self, methods: List[Method], chosen: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("手法の型")
        self.resize(980, 760)
        self.methods = copy.deepcopy(methods)
        self.row = -1
        self.list = QtWidgets.QListWidget()
        self.list.setMaximumWidth(210)
        buttons = []
        for text, slot in (("新しく作る", self.add), ("複製する", self.copy), ("削除する", self.remove)):
            b = QtWidgets.QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, f=slot: f())
            buttons.append(b)
        self.name = QtWidgets.QLineEdit()
        self.name.textEdited.connect(self._renamed)
        self.idea = QtWidgets.QPlainTextEdit()
        self.idea.setPlaceholderText("この手法の考え方（どんな場面で、何をねらうか）")
        self.idea.setMaximumHeight(80)
        self.steps = [StepRow(n) for n in range(1, len(STEPS) + 1)]
        self.max_units = QtWidgets.QSpinBox()
        self.max_units.setRange(1, 1000)
        self.max_units.setSuffix(" 単元まで")
        self.stop_loss = QtWidgets.QDoubleSpinBox()
        self.stop_loss.setRange(0, 100)
        self.stop_loss.setDecimals(1)
        self.stop_loss.setSuffix(" %")
        self.stop_loss.setSpecialValueText("決めない")
        inner = QtWidgets.QWidget()
        form = QtWidgets.QVBoxLayout(inner)
        head = QtWidgets.QFormLayout()
        head.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        head.addRow("名前", self.name)
        head.addRow("考え方", self.idea)
        form.addLayout(head)
        for row in self.steps:
            form.addWidget(row)
        foot = QtWidgets.QFormLayout()
        foot.addRow("買いを持つのは", self.max_units)
        foot.addRow("やめる条件：全体の損が入金額の", self.stop_loss)
        form.addLayout(foot)
        form.addStretch(1)
        self.scroll = QtWidgets.QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setWidget(inner)
        side = QtWidgets.QVBoxLayout()
        side.addWidget(self.list, 1)
        for b in buttons:
            side.addWidget(b)
        body = QtWidgets.QHBoxLayout()
        body.addLayout(side)
        body.addWidget(self.scroll, 1)
        box = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Save
                                         | QtWidgets.QDialogButtonBox.StandardButton.Cancel)
        box.button(QtWidgets.QDialogButtonBox.StandardButton.Save).setText("保存")
        box.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText("キャンセル")
        box.accepted.connect(self.accept)
        box.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel(
            "段階ごとに、動く合図と数を決めます。練習中に合図が出ると知らせ、注文が型どおりかを確かめます。"))
        layout.addLayout(body, 1)
        layout.addWidget(box)
        for m in self.methods:
            self.list.addItem(m.name)
        self.list.currentRowChanged.connect(self._changed)
        self.list.setCurrentRow(next((i for i, m in enumerate(self.methods) if m.id == chosen), 0))
        self.scroll.setEnabled(bool(self.methods))

    @property
    def chosen(self) -> str:
        """保存したときに選んでいた型。"""
        return self.methods[self.row].id if 0 <= self.row < len(self.methods) else ""

    def _store(self) -> None:
        if 0 <= self.row < len(self.methods):
            m = self.methods[self.row]
            m.name, m.idea = self.name.text().strip() or "名前なし", self.idea.toPlainText().strip()
            m.steps = [row.value() for row in self.steps]
            m.max_units, m.stop_loss = self.max_units.value(), self.stop_loss.value()

    def _changed(self, row: int) -> None:
        self._store()
        self.row = row
        self.scroll.setEnabled(0 <= row < len(self.methods))
        if not 0 <= row < len(self.methods):
            return
        m = self.methods[row]
        self.name.setText(m.name)
        self.idea.setPlainText(m.idea)
        for widget, step in zip(self.steps, m.steps):
            widget.load(step)
        self.max_units.setValue(m.max_units)
        self.stop_loss.setValue(m.stop_loss)

    def _renamed(self, text: str) -> None:
        self.list.currentItem().setText(text)

    def _append(self, method: Method) -> None:
        self.methods.append(method)
        self.list.addItem(method.name)
        self.list.setCurrentRow(len(self.methods) - 1)

    def add(self) -> None:
        self._append(Method("新しい手法", steps=[Step() for _ in STEPS]))

    def copy(self) -> None:
        self._store()
        if self.row >= 0:
            source = copy.deepcopy(self.methods[self.row])
            self._append(Method(f"{source.name} の写し", source.idea, source.steps, source.max_units, source.stop_loss))

    def remove(self) -> None:
        row, self.row = self.row, -1  # 消す型に、画面の内容を書き戻さない
        if row >= 0:
            del self.methods[row]
            self.list.blockSignals(True)  # 消している途中の行番号で _changed を呼ばない
            self.list.takeItem(row)
            self.list.blockSignals(False)
            self.row = -1
            self._changed(self.list.currentRow())

    def accept(self) -> None:
        self._store()
        super().accept()
