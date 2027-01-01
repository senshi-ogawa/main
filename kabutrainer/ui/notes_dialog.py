"""取引のコツ帳。テーマ別に書きため、テキストに書き出す。書いた内容は閉じるときに保存する。"""
from __future__ import annotations

import copy
from pathlib import Path

from PySide6 import QtCore, QtWidgets

from ..rules import THEMES, Note, notes_text

ALL = "すべてのテーマ"
ROLE = QtCore.Qt.ItemDataRole.UserRole


class NotesDialog(QtWidgets.QDialog):
    def __init__(self, notes, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("取引のコツ帳")
        self.resize(760, 520)
        self.notes = copy.deepcopy(notes)

        self.filter = QtWidgets.QComboBox()
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("題と本文を検索")
        self.list = QtWidgets.QListWidget()
        self.theme = QtWidgets.QComboBox()
        self.theme.setEditable(True)  # 自分でテーマを足せる
        self.title = QtWidgets.QLineEdit()
        self.title.setPlaceholderText("題")
        self.body = QtWidgets.QPlainTextEdit()
        self.body.setPlaceholderText("自分の言葉で、コツや気づいたことを書きます")
        add = QtWidgets.QPushButton("新しいコツ")
        self.delete = QtWidgets.QPushButton("削除")
        export = QtWidgets.QPushButton("テキストに書き出す")
        close = QtWidgets.QPushButton("閉じる")
        for b in (add, self.delete, export, close):
            b.setAutoDefault(False)

        left = QtWidgets.QVBoxLayout()
        left.addWidget(self.filter)
        left.addWidget(self.search)
        left.addWidget(self.list, 1)
        left.addWidget(add)
        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.addRow("テーマ", self.theme)
        form.addRow("題", self.title)
        right = QtWidgets.QVBoxLayout()
        right.addLayout(form)
        right.addWidget(self.body, 1)
        right.addWidget(self.delete, 0, QtCore.Qt.AlignmentFlag.AlignRight)
        top = QtWidgets.QHBoxLayout()
        top.addLayout(left, 2)
        top.addLayout(right, 3)
        bottom = QtWidgets.QHBoxLayout()
        bottom.addWidget(export)
        bottom.addStretch(1)
        bottom.addWidget(close)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(top, 1)
        layout.addLayout(bottom)

        add.clicked.connect(self.add_note)
        self.delete.clicked.connect(self.ask_delete)
        export.clicked.connect(self.ask_export)
        close.clicked.connect(self.accept)
        self.filter.currentTextChanged.connect(lambda _: self._fill())
        self.search.textChanged.connect(lambda _: self._fill())
        self.list.currentItemChanged.connect(lambda *_: self._show())
        self.theme.currentTextChanged.connect(lambda _: self._store())
        self.title.textChanged.connect(lambda _: self._store())
        self.body.textChanged.connect(self._store)
        self._loading = False
        self._themes()
        self._fill()

    def _themes(self) -> None:
        names = list(dict.fromkeys(THEMES + [n.theme for n in self.notes if n.theme]))
        current = self.filter.currentText() or ALL
        self.filter.blockSignals(True)
        self.filter.clear()
        self.filter.addItems([ALL] + names)
        self.filter.setCurrentText(current)
        self.filter.blockSignals(False)
        self._loading = True
        theme = self.theme.currentText()
        self.theme.clear()
        self.theme.addItems(names)
        self.theme.setCurrentText(theme)
        self._loading = False

    @staticmethod
    def _label(note: Note) -> str:
        return f"［{note.theme}］{note.title or '（題なし）'}"

    def current(self):
        item = self.list.currentItem()
        return next((n for n in self.notes if item and n.id == item.data(ROLE)), None)

    def _fill(self, select: str = "") -> None:
        note = self.current()
        select = select or (note.id if note else "")
        theme, word = self.filter.currentText(), self.search.text().strip().lower()
        self.list.blockSignals(True)
        self.list.clear()
        for n in self.notes:
            if theme not in (ALL, n.theme) or word not in f"{n.title}\n{n.body}".lower():
                continue
            item = QtWidgets.QListWidgetItem(self._label(n))
            item.setData(ROLE, n.id)
            self.list.addItem(item)
            if n.id == select:
                self.list.setCurrentItem(item)
        if self.list.currentItem() is None and self.list.count():
            self.list.setCurrentRow(0)
        self.list.blockSignals(False)
        self._show()

    def _show(self) -> None:
        note = self.current()
        self._loading = True
        for w in (self.theme, self.title, self.body, self.delete):
            w.setEnabled(note is not None)
        self.theme.setCurrentText(note.theme if note else "")
        self.title.setText(note.title if note else "")
        self.body.setPlainText(note.body if note else "")
        self._loading = False

    def _store(self) -> None:
        note = self.current()
        if self._loading or note is None:
            return
        note.theme = self.theme.currentText().strip() or "その他"
        note.title = self.title.text()
        note.body = self.body.toPlainText()
        self.list.currentItem().setText(self._label(note))

    def add_note(self) -> None:
        theme = self.filter.currentText()
        note = Note(THEMES[0] if theme == ALL else theme)
        self.notes.append(note)
        self.search.clear()
        self._themes()
        self._fill(note.id)
        self.title.setFocus()

    def remove_current(self) -> None:
        note = self.current()
        if note:
            self.notes.remove(note)
            self.list.clear()
            self._fill()

    def ask_delete(self) -> None:
        if QtWidgets.QMessageBox.question(self, "確認", "このコツを削除しますか？") \
                == QtWidgets.QMessageBox.StandardButton.Yes:
            self.remove_current()

    def ask_export(self) -> None:
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "書き出し", str(Path.home() / "Documents" / "コツ帳.txt"), "テキスト (*.txt)")
        if path:
            Path(path).write_text(notes_text(self.notes), encoding="utf-8")
