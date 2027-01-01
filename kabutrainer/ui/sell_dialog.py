"""売るときに、いつ買った分を何株売るかを選ぶ。"""
from __future__ import annotations

from typing import List

from PySide6 import QtCore, QtWidgets


class SellDialog(QtWidgets.QDialog):
    def __init__(self, lots: List[list], unit: int, price: float, rate: float = 1.0,
                 chosen: List[list] = (), parent=None) -> None:
        """lots は [建てた日, 数量, 価格, 換算]。price と rate は練習日の終値。"""
        super().__init__(parent)
        self.setWindowTitle("どれを売りますか")
        self.resize(660, 360)
        self.lots, self.unit, self.price, self.rate = lots, unit, price, rate
        before = dict(chosen)
        self.table = QtWidgets.QTableWidget(len(lots), 5)
        self.table.setHorizontalHeaderLabels(
            ["買った日", "買った価格", "持っている数", "今の終値での損益", "売る数"])
        self.table.verticalHeader().hide()
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.horizontalHeader().setSectionResizeMode(
            QtWidgets.QHeaderView.ResizeMode.Stretch)
        self.boxes = []
        for row, (date, qty, cost, cost_rate) in enumerate(lots):
            gain = qty * (price * rate - cost * cost_rate)
            for col, text in enumerate((date.replace("-", "/"), f"{cost:,.5g}", f"{qty:,}",
                                        f"{gain:+,.0f}円")):
                self.table.setItem(row, col, QtWidgets.QTableWidgetItem(text))
            box = QtWidgets.QSpinBox()
            box.setRange(0, qty)
            box.setSingleStep(unit)
            box.setGroupSeparatorShown(True)
            box.setValue(before.get(date, 0))
            box.valueChanged.connect(lambda _: self._update())
            self.table.setCellWidget(row, 4, box)
            self.boxes.append(box)
        self.total = QtWidgets.QLabel()
        everything = QtWidgets.QPushButton("全部売る")
        everything.setAutoDefault(False)
        everything.clicked.connect(lambda: [b.setValue(b.maximum()) for b in self.boxes])
        buttons = QtWidgets.QDialogButtonBox()
        self.ok = buttons.addButton("この内容で売る", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("キャンセル", QtWidgets.QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(self.table, 1)
        layout.addWidget(everything, 0, QtCore.Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.total)
        layout.addWidget(buttons)
        self._update()

    def picks(self) -> List[list]:
        return [[lot[0], b.value()] for lot, b in zip(self.lots, self.boxes) if b.value()]

    def _update(self) -> None:
        gain = sum(b.value() * (self.price * self.rate - lot[2] * lot[3])
                   for lot, b in zip(self.lots, self.boxes))
        total = sum(b.value() for b in self.boxes)
        bad = any(b.value() % self.unit for b in self.boxes)
        self.total.setText(
            f"数量は{self.unit:,}の倍数にしてください。" if bad else
            f"売る数の合計 <b>{total:,}</b>　今の終値なら <b>{gain:+,.0f}円</b>"
            "（実際の約定は次の日の始値です）")
        self.ok.setEnabled(bool(total) and not bad)
