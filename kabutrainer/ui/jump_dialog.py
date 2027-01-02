"""「条件で進める」の画面。何が起きたら止まるかを選ぶ。"""
from __future__ import annotations

from PySide6 import QtWidgets

from ..jump import Conditions


class JumpDialog(QtWidgets.QDialog):
    def __init__(self, conditions: Conditions, waiting: int, hourly: bool, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("条件で進める")
        step = "1時間" if hourly else "1日"
        intro = QtWidgets.QLabel(
            f"「何もしない」で{step}ずつ進め、次のどれかが起きた足で止まります。<br>"
            "入力中の注文があれば、最初の足で出します。")
        intro.setWordWrap(True)
        self.fill = QtWidgets.QCheckBox(f"予約注文が約定したら（予約中 {waiting}件）")
        self.touch = QtWidgets.QCheckBox("描いた水平線か直線に、値段が触れたら（直線は右へ延ばして見ます）")
        self.cross = QtWidgets.QCheckBox("表示している移動平均線どうしが交差したら")
        self.fill.setChecked(conditions.fill)
        self.touch.setChecked(conditions.touch)
        self.cross.setChecked(conditions.cross)
        self.most = QtWidgets.QSpinBox()
        self.most.setRange(1, 1000)
        self.most.setValue(conditions.most)
        self.most.setSuffix(" 本" if hourly else " 日")
        limit = QtWidgets.QHBoxLayout()
        limit.addWidget(QtWidgets.QLabel("何も起きなくても、"))
        limit.addWidget(self.most)
        limit.addWidget(QtWidgets.QLabel("進んだら止まる"))
        limit.addStretch(1)
        buttons = QtWidgets.QDialogButtonBox()
        self.ok = buttons.addButton("進める", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("やめる", QtWidgets.QDialogButtonBox.ButtonRole.RejectRole)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(intro)
        for box in (self.fill, self.touch, self.cross):
            layout.addWidget(box)
        layout.addLayout(limit)
        layout.addWidget(buttons)

    def conditions(self) -> Conditions:
        return Conditions(self.fill.isChecked(), self.touch.isChecked(), self.cross.isChecked(),
                          self.most.value())
