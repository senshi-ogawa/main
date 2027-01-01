"""手法の文章を見て、コピーやファイルへの保存をする画面。"""
from __future__ import annotations

from pathlib import Path
from typing import Callable, List

from PySide6 import QtWidgets

from ..rules import Method


class MethodTextDialog(QtWidgets.QDialog):
    """make(型, AIへの頼みごとを付けるか) が文章を返す。"""

    def __init__(self, methods: List[Method], chosen: str, make: Callable[[Method, bool], str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("手法の文章")
        self.resize(820, 720)
        self.methods, self.make = methods, make
        self.choice = QtWidgets.QComboBox()
        for m in methods:
            self.choice.addItem(m.name, m.id)
        self.choice.setCurrentIndex(max(0, self.choice.findData(chosen)))
        self.request = QtWidgets.QCheckBox("AIへの頼みごとを付ける")
        self.request.setChecked(True)
        self.text = QtWidgets.QPlainTextEdit()
        self.text.setReadOnly(True)
        self.state = QtWidgets.QLabel()
        copy = QtWidgets.QPushButton("文章をコピー")
        save = QtWidgets.QPushButton("ファイルに保存")
        close = QtWidgets.QPushButton("閉じる")
        copy.clicked.connect(self.copy_text)
        save.clicked.connect(self.ask_save)
        close.clicked.connect(self.accept)
        top = QtWidgets.QHBoxLayout()
        top.addWidget(QtWidgets.QLabel("手法の型"))
        top.addWidget(self.choice, 1)
        top.addWidget(self.request)
        bottom = QtWidgets.QHBoxLayout()
        bottom.addWidget(self.state, 1)
        for b in (copy, save, close):
            b.setAutoDefault(False)
            bottom.addWidget(b)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel("型の決まりと、その型を使った練習の記録をまとめた文章です。コピーしてAIに貼り付けられます。"))
        layout.addLayout(top)
        layout.addWidget(self.text, 1)
        layout.addLayout(bottom)
        self.choice.currentIndexChanged.connect(lambda _: self.update_text())
        self.request.toggled.connect(lambda _: self.update_text())
        self.update_text()

    def update_text(self) -> None:
        self.text.setPlainText(self.make(self.methods[self.choice.currentIndex()], self.request.isChecked()))
        self.state.setText(f"{len(self.text.toPlainText()):,}文字")

    def copy_text(self) -> None:
        QtWidgets.QApplication.clipboard().setText(self.text.toPlainText())
        self.state.setText("コピーしました。")

    def ask_save(self) -> None:
        name = "".join("_" if c in '\\/:*?"<>|' else c for c in self.choice.currentText())
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "手法の文章を保存", str(Path.home() / "Documents" / f"手法_{name}.md"), "文章 (*.md *.txt)")
        if path:
            try:
                Path(path).write_text(self.text.toPlainText(), encoding="utf-8")
                self.state.setText(f"「{Path(path).name}」に保存しました。")
            except OSError as e:
                self.state.setText(f"保存できませんでした: {e}")
