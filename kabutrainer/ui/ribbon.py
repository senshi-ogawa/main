"""タブ式のリボン。後のステップで作る機能は、押せない状態で置いておく。"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6 import QtCore, QtWidgets

from .flow import FlowBox


class Ribbon(QtWidgets.QTabWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setDocumentMode(True)
        self.setUsesScrollButtons(True)
        self.buttons: dict[str, QtWidgets.QToolButton] = {}

    def add_page(self, title: str) -> FlowBox:
        page = FlowBox()
        self.addTab(page, title)
        return page

    def add_button(self, page: FlowBox, text: str,
                   action: Optional[Callable] = None, later: str = "") -> QtWidgets.QToolButton:
        button = QtWidgets.QToolButton()
        button.setText(text)
        button.setMinimumHeight(28)
        button.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        if action is not None:
            button.clicked.connect(lambda _=False: action())
        else:
            button.setEnabled(False)
            button.setToolTip(f"{later}で使えるようになります")
        page.flow.addWidget(button)
        self.buttons[text] = button
        return button

    def add_label(self, page: FlowBox, text: str) -> QtWidgets.QLabel:
        """ボタンのまとまりの見出し。"""
        label = QtWidgets.QLabel(text)
        label.setStyleSheet("color:#555; font-weight:bold; padding-left:8px;")
        label.setProperty("heading", True)
        page.flow.addWidget(label)
        return label

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        for i in range(self.count()):  # 隠れているタブも揃え、切り替えても高さが変わらないようにする
            self.widget(i).fit(self.width())
