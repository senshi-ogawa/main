"""タブ式のリボン。後のステップで作る機能は、押せない状態で置いておく。"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6 import QtCore, QtWidgets


class Ribbon(QtWidgets.QTabWidget):
    def __init__(self) -> None:
        super().__init__()
        self.setDocumentMode(True)
        self.buttons: dict[str, QtWidgets.QToolButton] = {}

    def add_page(self, title: str) -> QtWidgets.QHBoxLayout:
        page = QtWidgets.QWidget()
        row = QtWidgets.QHBoxLayout(page)
        row.setContentsMargins(6, 2, 6, 2)
        row.addStretch(1)
        self.addTab(page, title)
        return row

    def add_button(self, row: QtWidgets.QHBoxLayout, text: str,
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
        row.insertWidget(row.count() - 1, button)
        self.buttons[text] = button
        return button
