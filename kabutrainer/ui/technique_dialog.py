"""予想の手法を選ぶ画面と、新しい手法を読み込む画面。"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Callable, List, Optional

from PySide6 import QtCore, QtGui, QtWidgets

from .. import technique as tq
from ..formula import FormulaError

ROLE = QtCore.Qt.ItemDataRole.UserRole
CHECKED, UNCHECKED = QtCore.Qt.CheckState.Checked, QtCore.Qt.CheckState.Unchecked
OWN_TITLE = "自分で登録した手法"
BUILT_TITLE = "アプリに入っている手法"
OWN_COLOR = "#2e7d32"
EMPTY_HINT = "まだありません。「手法を読み込む…」で、自分の手法を足せます。"


def _button(text: str, slot: Callable) -> QtWidgets.QPushButton:
    b = QtWidgets.QPushButton(text)
    b.setAutoDefault(False)
    b.clicked.connect(lambda _=False: slot())
    return b


class AddDialog(QtWidgets.QDialog):
    """手法を読み込む。result に登録する手法が入る。check(手法) は今のチャートで試した結果を返す。"""

    def __init__(self, library: tq.Library, check: Callable[[tq.Technique], str], text: str = "", parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("予想の手法を読み込む")
        self.resize(820, 760)
        self.library, self.check = library, check
        self.found: List[tq.Technique] = []
        self.material = QtWidgets.QPlainTextEdit()
        self.material.setPlaceholderText("登録したい手法の説明を、ここに書くか貼り付けます。本の写真などは、AIアプリのほうに直接添付してください。")
        self.answer = QtWidgets.QPlainTextEdit(text)
        self.answer.setPlaceholderText("AIの答えを、そのまま貼り付けます。前後に文章が付いていてもかまいません。")
        self.state = QtWidgets.QTextBrowser()
        self.state.setMaximumHeight(190)
        self.add = _button("登録する", self.accept)
        self.error = ""
        self.fix = _button("間違いをコピー（AIに直してもらう）", self.copy_error)
        layout = QtWidgets.QVBoxLayout(self)
        ask = QtWidgets.QGroupBox("1. 手法の説明を、AIに登録用の形へ直してもらう")
        column = QtWidgets.QVBoxLayout(ask)
        column.addWidget(self.material)
        self.copied = QtWidgets.QLabel()
        row = QtWidgets.QHBoxLayout()
        row.addWidget(_button("AIへの依頼文をコピー", self.copy_request))
        row.addWidget(self.copied, 1)
        column.addLayout(row)
        paste = QtWidgets.QGroupBox("2. AIの答えを貼り付ける（またはファイルを選ぶ）")
        column = QtWidgets.QVBoxLayout(paste)
        column.addWidget(self.answer)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(_button("ファイルから読む…", self.ask_files))
        row.addStretch(1)
        column.addLayout(row)
        layout.addWidget(ask, 2)
        layout.addWidget(paste, 3)
        layout.addWidget(QtWidgets.QLabel("3. 内容を確かめて登録する"))
        layout.addWidget(self.state)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.fix)
        row.addStretch(1)
        row.addWidget(self.add)
        row.addWidget(_button("やめる", self.reject))
        layout.addLayout(row)
        if text:
            ask.hide()
        self.answer.textChanged.connect(self.update_state)
        self.update_state()

    def copy_request(self) -> None:
        QtWidgets.QApplication.clipboard().setText(tq.request(self.material.toPlainText()))
        self.copied.setText("コピーしました。AIアプリに貼り付けて送ってください。")

    def copy_error(self) -> None:
        QtWidgets.QApplication.clipboard().setText(
            f"先ほどのJSONは、次の理由で登録できませんでした。直したJSONの全体を、もう一度書いてください。\n\n{self.error}")
        self.fix.setText("コピーしました")

    def update_state(self) -> None:
        self.found, self.error = [], ""
        text = self.answer.toPlainText()
        if text.strip():
            try:
                self.found = tq.read(text)
            except FormulaError as e:
                self.error = str(e)
        self.fix.setText("間違いをコピー（AIに直してもらう）")
        self.fix.setVisible(bool(self.error))
        self.add.setEnabled(bool(self.found))
        self.add.setText(f"{len(self.found)}件を登録する" if self.found else "登録する")
        lines = [f"登録できません。{self.error}"] if self.error else [
            f"「{t.name}」（{t.category}）{'　※同じ名前の手法を置き換えます' if t.id in self.library.own else ''}\n　{self.check(t)}"
            for t in self.found]
        self.state.setPlainText("\n".join(lines))

    def ask_files(self) -> None:
        paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
            self, "手法のファイルを読む", str(Path.home() / "Documents"), "手法のファイル (*.json *.txt *.md)")
        if paths:
            self.read_files([Path(p) for p in paths])

    def read_files(self, paths: List[Path]) -> None:
        """いくつかのファイルの手法を、1つにまとめて貼り付け欄に入れる。"""
        items, wrong = [], []
        for path in paths:
            try:
                items += [t.to_dict() for t in tq.read(path.read_text(encoding="utf-8"))]
            except (OSError, ValueError) as e:
                wrong.append(f"{path.name}: {e}")
        if items:
            self.answer.setPlainText(json.dumps(items, ensure_ascii=False, indent=1))
        if wrong:
            self.error = "\n".join(wrong)
            self.state.setPlainText("\n".join(["読めなかったファイル", *wrong, "", self.state.toPlainText()]))


class TechniqueDialog(QtWidgets.QDialog):
    """手法のデータベース。印を付けた手法だけを、練習パネルとチャートに出す。"""

    changed = QtCore.Signal()

    def __init__(self, library: tq.Library, check: Callable[[tq.Technique], str], parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("予想の手法")
        self.resize(900, 640)
        self.library, self.check = library, check
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("名前や説明で探す")
        self.search.setClearButtonEnabled(True)
        self.only = QtWidgets.QCheckBox("表示中の手法だけ")
        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.detail = QtWidgets.QTextBrowser()
        self.count = QtWidgets.QLabel()
        self.edit = _button("編集", self.ask_edit)
        self.delete = _button("削除", self.ask_delete)
        left = QtWidgets.QVBoxLayout()
        left.addWidget(self.search)
        left.addWidget(self.only)
        left.addWidget(self.tree, 1)
        left.addWidget(self.count)
        body = QtWidgets.QHBoxLayout()
        body.addLayout(left, 2)
        body.addWidget(self.detail, 3)
        row = QtWidgets.QHBoxLayout()
        for b in (_button("手法を読み込む…", self.ask_add), self.edit, self.delete, _button("書き出す…", self.ask_export)):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(_button("すべて外す", self.clear))
        row.addWidget(_button("閉じる", self.accept))
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(QtWidgets.QLabel("印を付けた手法だけが、練習パネルの「節目と予想」とチャートに出ます。"))
        layout.addLayout(body, 1)
        layout.addLayout(row)
        self.search.textChanged.connect(lambda _: self.fill())
        self.only.toggled.connect(lambda _: self.fill())
        self.tree.itemChanged.connect(self._checked)
        self.tree.currentItemChanged.connect(lambda *_: self._show())
        self.fill()

    def fill(self, select: str = "") -> None:
        """自分で登録した手法と、アプリに入っている手法を分けて並べる。それぞれの中は種類ごと。"""
        select = select or (self.current.id if self.current else "")
        words = self.search.text().lower().split()
        self.tree.blockSignals(True)
        self.tree.clear()
        first = None
        for own, title in ((True, OWN_TITLE), (False, BUILT_TITLE)):
            every = [t for t in self.library.all() if t.own == own]
            shown = [t for t in every if self._wanted(t, words)]
            if not shown and (words or self.only.isChecked() or not own):
                continue
            section = QtWidgets.QTreeWidgetItem(self.tree, [f"{title}（{len(every)}件）"])
            section.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
            font = section.font(0)
            font.setBold(True)
            section.setFont(0, font)
            section.setForeground(0, QtGui.QBrush(QtGui.QColor(OWN_COLOR if own else "#444444")))
            section.setExpanded(True)
            if not every:
                hint = QtWidgets.QTreeWidgetItem(section, [EMPTY_HINT])
                hint.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
                hint.setForeground(0, QtGui.QBrush(QtGui.QColor("#777777")))
                continue
            groups = {}
            for t in shown:
                if t.category not in groups:
                    groups[t.category] = QtWidgets.QTreeWidgetItem(section, [t.category])
                    groups[t.category].setExpanded(True)
                item = QtWidgets.QTreeWidgetItem(groups[t.category], [t.name])
                item.setData(0, ROLE, t)
                item.setCheckState(0, CHECKED if t.id in self.library.chosen else UNCHECKED)
                first = first or item
                if t.id == select:
                    self.tree.setCurrentItem(item)
        if self.tree.currentItem() is None and first is not None:
            self.tree.setCurrentItem(first)
        self.tree.blockSignals(False)
        self._show()

    def _wanted(self, t: tq.Technique, words: List[str]) -> bool:
        text = " ".join((t.name, t.category, t.summary, t.source)).lower()
        return all(w in text for w in words) and (not self.only.isChecked() or t.id in self.library.chosen)

    @property
    def current(self) -> Optional[tq.Technique]:
        item = self.tree.currentItem()
        return item.data(0, ROLE) if item else None

    def _show(self) -> None:
        t = self.current
        badge = (f"<p style='color:{OWN_COLOR};'><b>{OWN_TITLE}</b></p>" if t and t.own
                 else f"<p style='color:#666;'>{BUILT_TITLE}</p>")
        self.detail.setHtml(badge + tq.describe(t) + f"<p style='color:#555;'>{tq.escape(self.check(t))}</p>" if t else "")
        self.edit.setEnabled(t is not None)
        self.edit.setText("編集…" if t is None or t.own else "複製して編集…")
        self.delete.setEnabled(t is not None and t.own)
        own = len(self.library.own)
        self.count.setText(f"自分で登録した手法 {own}件、アプリに入っている手法 {len(self.library.all()) - own}件"
                           f"（表示中は{len(self.library.active())}件）")

    def _checked(self, item: QtWidgets.QTreeWidgetItem, _column: int) -> None:
        t = item.data(0, ROLE)
        if t is not None:
            self.library.choose(t.id, item.checkState(0) == CHECKED)
            self._show()
            self.changed.emit()

    def clear(self) -> None:
        self.library.chosen = []
        self.library.save()
        self.fill()
        self.changed.emit()

    def add(self, items: List[tq.Technique]) -> None:
        self.library.add(items)
        self.search.clear()
        self.fill(items[0].id)
        self.changed.emit()

    def ask_add(self, text: str = "") -> None:
        dialog = AddDialog(self.library, self.check, text, self)
        if dialog.exec() == QtWidgets.QDialog.DialogCode.Accepted and dialog.found:
            self.add(dialog.found)

    def edit_text(self) -> str:
        """編集する手法の文章。最初から入っている手法は、別の名前の写しにする。"""
        d = self.current.to_dict()
        if not self.current.own:
            d["name"] += "（自分用）"
        return json.dumps(d, ensure_ascii=False, indent=1)

    def ask_edit(self) -> None:
        if self.current:
            self.ask_add(self.edit_text())

    def ask_delete(self) -> None:
        t = self.current
        if t and t.own and QtWidgets.QMessageBox.question(
                self, "予想の手法", f"「{t.name}」を削除しますか？ 元に戻せません。") == QtWidgets.QMessageBox.StandardButton.Yes:
            self.remove(t)

    def remove(self, t: tq.Technique) -> None:
        self.library.remove(t.id)
        self.fill()
        self.changed.emit()

    def ask_export(self) -> None:
        own = [t.to_dict() for t in self.library.own.values()]
        if not own:
            QtWidgets.QMessageBox.information(self, "予想の手法", "読み込んだ手法は、まだありません。")
            return
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self, "読み込んだ手法を書き出す", str(Path.home() / "Documents" / "予想の手法.json"), "手法のファイル (*.json)")
        if path:
            try:
                Path(path).write_text(json.dumps({"techniques": own}, ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError as e:
                QtWidgets.QMessageBox.warning(self, "予想の手法", f"保存できませんでした: {e}")
