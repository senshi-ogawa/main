"""練習パネル（右下）。数量、買い・売り・何もしない、理由メモ、建玉と助言、売買の履歴。"""
from __future__ import annotations

from PySide6 import QtCore, QtWidgets

from .. import outlook as ol
from .. import technique as tq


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
        self.forecast = QtWidgets.QLabel()
        self.forecast.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.forecast.setWordWrap(True)
        self.forecast.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        self.forecast.setContentsMargins(6, 6, 6, 6)
        self.forecast.setStyleSheet("background:white; color:#222;")
        around = QtWidgets.QScrollArea()
        around.setWidgetResizable(True)
        around.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        around.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        around.setWidget(self.forecast)
        self.techniques = _button("手法を選ぶ・読み込む")
        self.advice2 = _button("")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.techniques, 1)
        row.addWidget(self.advice2)
        # 節目の重要度ごとに、出すか隠すか
        levels = QtWidgets.QHBoxLayout()
        levels.setSpacing(4)
        title = QtWidgets.QLabel("出す節目：")
        title.setStyleSheet("color:#333;")
        levels.addWidget(title)
        self.levels: dict = {}
        for level, name in tq.LEVELS.items():
            box = QtWidgets.QCheckBox(f"{tq.LEVEL_MARKS[level]}{name}")
            box.setChecked(True)
            box.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
            box.setStyleSheet(f"color:{tq.LEVEL_COLORS[level]};")
            box.setToolTip({1: "長い期間の節目や、いくつもの手法が重なる節目", 2: "よく使われる節目",
                            3: "短い期間や、それだけでは弱い節目"}[level])
            levels.addWidget(box)
            self.levels[level] = box
        levels.addStretch(1)
        page = QtWidgets.QWidget()
        inside = QtWidgets.QVBoxLayout(page)
        inside.setContentsMargins(0, 2, 0, 0)
        inside.setSpacing(2)
        inside.addLayout(row)
        inside.addLayout(levels)
        inside.addWidget(around, 1)
        self.tabs.addTab(page, "節目と予想")
        self._build_outlook()
        self.tabs.addTab(self.history, "売買の履歴")
        self.show_advice(True)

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

    def _build_outlook(self) -> None:
        self.outlook = QtWidgets.QLabel()
        self.outlook.setTextFormat(QtCore.Qt.TextFormat.RichText)
        self.outlook.setWordWrap(True)
        self.outlook.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        self.outlook.setContentsMargins(6, 6, 6, 6)
        self.outlook.setStyleSheet("background:white; color:#222;")
        around = QtWidgets.QScrollArea()
        around.setWidgetResizable(True)
        around.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        around.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        around.setWidget(self.outlook)
        self.outlook_days = QtWidgets.QComboBox()
        self.outlook_days.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        for days in ol.HORIZONS:
            self.outlook_days.addItem(f"{days}日後まで", days)
        self.advice3 = _button("")
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.outlook_days, 1)
        row.addWidget(self.advice3)
        self.outlook_page = QtWidgets.QWidget()
        inside = QtWidgets.QVBoxLayout(self.outlook_page)
        inside.setContentsMargins(0, 2, 0, 0)
        inside.setSpacing(2)
        inside.addLayout(row)
        inside.addWidget(around, 1)
        self.tabs.insertTab(0, self.outlook_page, "今後の見通し")   # 主に見るものなので、初めに出す
        self.tabs.setCurrentIndex(0)

    def show_advice(self, on: bool) -> None:
        for b in (self.advice, self.advice2, self.advice3):
            b.setText("助言を隠す (a)" if on else "助言を出す (a)")
