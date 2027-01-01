"""練習パネル（右下）。数量、買い・売り・何もしない、理由メモ、建玉と助言、売買の履歴。"""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets


def _button(text: str) -> QtWidgets.QPushButton:
    b = QtWidgets.QPushButton(text)
    b.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
    b.setAutoDefault(False)
    return b


class PracticePanel(QtWidgets.QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.summary = QtWidgets.QLabel()
        self.summary.setWordWrap(True)
        self.buy = _button("買い (b)")
        self.sell = _button("売り (s)")
        self.nothing = _button("何もしない (Esc)")
        self.quantity = QtWidgets.QSpinBox()
        self.quantity.setRange(0, 100_000_000)
        self.quantity.setGroupSeparatorShown(True)
        self.order_label = QtWidgets.QLabel()
        self.rule_label = QtWidgets.QLabel()
        self.rule_label.setWordWrap(True)
        self.memo = QtWidgets.QLineEdit()
        self.memo.setPlaceholderText("理由メモ (m)。空欄でも進めます")
        self.next = _button("次の日へ (→)")
        self.end = _button("取引を終了")
        self.history = QtWidgets.QTreeWidget()
        self.history.setHeaderLabels(["判断日", "判断", "数量", "約定価格", "ルール", "理由・結果", "手法の型"])
        self.history.setRootIsDecorated(False)
        self.history.header().moveSection(6, 5)
        self.history.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        for col, width in enumerate((68, 74, 40, 58, 72, 120, 72)):
            self.history.setColumnWidth(col, width)

        self.position = QtWidgets.QLabel()
        self.position.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.position.setWordWrap(True)
        self.position.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        self.position.setContentsMargins(6, 6, 6, 6)
        self.position.setStyleSheet("background:white; color:#222;")
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        scroll.setWidget(self.position)
        self.tabs = QtWidgets.QTabWidget()
        self.tabs.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)  # 矢印キーは次の日へ進むのに使う
        self.tabs.tabBar().setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.method = QtWidgets.QComboBox()
        self.method.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.edit_method = _button("型を編集")
        self.advice = _button("")  # 助言の表示と非表示。文字は show_advice が決める
        self.show_advice(True)
        pick = QtWidgets.QHBoxLayout()
        pick.addWidget(QtWidgets.QLabel("手法の型"))
        pick.addWidget(self.method, 1)
        pick.addWidget(self.edit_method)
        pick.addWidget(self.advice)
        page = QtWidgets.QWidget()
        inside = QtWidgets.QVBoxLayout(page)
        inside.setContentsMargins(0, 2, 0, 0)
        inside.setSpacing(2)
        inside.addLayout(pick)
        inside.addWidget(scroll, 1)
        self.tabs.addTab(page, "建玉と助言")
        self.tabs.addTab(self.history, "売買の履歴")

        choose = QtWidgets.QHBoxLayout()
        for b in (self.buy, self.sell, self.nothing):
            choose.addWidget(b)
        amount = QtWidgets.QHBoxLayout()
        amount.addWidget(QtWidgets.QLabel("数量"))
        amount.addWidget(self.quantity)
        amount.addWidget(self.order_label, 1)
        bottom = QtWidgets.QHBoxLayout()
        bottom.addWidget(self.next, 2)
        bottom.addWidget(self.end, 1)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)
        layout.addWidget(self.summary)
        layout.addLayout(choose)
        layout.addLayout(amount)
        layout.addWidget(self.rule_label)
        layout.addWidget(self.memo)
        layout.addLayout(bottom)
        layout.addWidget(self.tabs, 1)

    def show_advice(self, on: bool) -> None:
        self.advice.setText("助言を隠す (a)" if on else "助言を出す (a)")
