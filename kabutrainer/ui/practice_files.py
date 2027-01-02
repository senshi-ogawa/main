"""練習のファイル。起動時の選択、保存、呼び出し。"""
from __future__ import annotations

import datetime as dt
import json
from dataclasses import asdict
from pathlib import Path
from typing import List, Optional, Tuple

from PySide6 import QtCore, QtGui, QtWidgets

from .. import APP_TITLE
from .. import hourly as hr
from .. import practice as pr
from .. import practice_file as pf
from .. import rules as rl
from ..drawings import ShapeBook
from . import fonts

SAVE, DISCARD, CANCEL = "save", "discard", "cancel"
# 変えても「保存していない変更」とみなさない、画面の置き方だけの項目
LAYOUT_KEYS = ("layout", "layout_version", "geometry", "action_pos", "draw_pos", "level_pos", "show_stalls",
               "show_advice", "stored_only")
RECENT = 20


class StartDialog(QtWidgets.QDialog):
    """新しく始めるか、続きを行うかを選ぶ。choice は "new"、"resume"、Path のどれか。"""

    def __init__(self, files: List[pf.Info], resume: Optional[Tuple[str, str]], parent=None) -> None:
        super().__init__(parent)
        self.choice = None
        self.setWindowTitle(APP_TITLE)
        self.resize(620, 520)
        self.new = self._big("新しく練習を始める", "ファイルの新規作成")
        self.new.clicked.connect(lambda: self._choose("new"))
        label = QtWidgets.QLabel(fonts.sized("<b style='font-size:16px'>練習の続きを行う</b>　ファイルを呼び出す"))
        self.list = QtWidgets.QTreeWidget()
        self.list.setHeaderLabels(["ファイル名", "銘柄", "練習日", "保存した日時"])
        self.list.setRootIsDecorated(False)
        header = self.list.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for col, width in ((1, 150), (2, 90), (3, 130)):
            header.resizeSection(col, width)
        if resume:
            self._add("resume", ["前回の続き", *resume, "保存していません"])
        for info in files:
            self._add(info.path, [info.path.stem, info.title, hr.full(info.day) if info.day[:1].isdigit() else info.day,
                                  info.saved_at.replace("-", "/")])
        self.list.itemDoubleClicked.connect(lambda *_: self._open())
        self.list.itemSelectionChanged.connect(lambda: self.open.setEnabled(bool(self.list.selectedItems())))
        empty = QtWidgets.QLabel("保存した練習は、まだありません。")
        empty.setStyleSheet("color:#666;")
        empty.setVisible(not self.list.topLevelItemCount())
        other = QtWidgets.QPushButton("ほかの場所のファイルを開く…")
        other.setAutoDefault(False)
        other.clicked.connect(self._other)
        self.open = QtWidgets.QPushButton("選んだ練習を開く")
        self.open.setEnabled(False)
        self.open.setDefault(True)
        self.open.clicked.connect(self._open)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(other)
        row.addStretch(1)
        row.addWidget(self.open)
        layout = QtWidgets.QVBoxLayout(self)
        layout.setContentsMargins(20, 20, 20, 20)
        layout.setSpacing(10)
        layout.addWidget(self.new)
        layout.addSpacing(8)
        layout.addWidget(label)
        layout.addWidget(empty)
        layout.addWidget(self.list, 1)
        layout.addLayout(row)
        if self.list.topLevelItemCount():
            self.list.setCurrentItem(self.list.topLevelItem(0))

    @staticmethod
    def _big(text: str, note: str) -> QtWidgets.QPushButton:
        b = QtWidgets.QPushButton(f"{text}\n{note}")
        b.setAutoDefault(False)
        b.setMinimumHeight(72)
        fonts.style(b, "QPushButton { background:#2c8a4b; color:white; border:none; border-radius:10px;"
                        "font-size:17px; font-weight:bold; } QPushButton:hover { background:#247a41; }")
        return b

    def _add(self, choice, texts: List[str]) -> None:
        item = QtWidgets.QTreeWidgetItem(texts)
        item.setData(0, QtCore.Qt.ItemDataRole.UserRole, str(choice))
        if isinstance(choice, Path):
            item.setToolTip(0, str(choice))
        self.list.addTopLevelItem(item)

    def _choose(self, choice) -> None:
        self.choice = choice
        self.accept()

    def _open(self) -> None:
        items = self.list.selectedItems()
        if items:
            value = items[0].data(0, QtCore.Qt.ItemDataRole.UserRole)
            self._choose(value if value == "resume" else Path(value))

    def _other(self) -> None:
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, "練習のファイルを開く", str(Path.home() / "Documents"), f"練習のファイル (*{pf.SUFFIX})")
        if path:
            self._choose(Path(path))


class SaveDialog(QtWidgets.QDialog):
    """保存する名前と場所。closing なら「保存しない」も選べる。"""

    def __init__(self, message: str, name: str, folder: Path, closing: bool, current: Optional[Path], parent=None) -> None:
        super().__init__(parent)
        self.folder, self.current, self.result_choice = folder, current, CANCEL
        self.setWindowTitle("練習の保存")
        self.setMinimumWidth(520)
        text = QtWidgets.QLabel(message)
        text.setWordWrap(True)
        self.name = QtWidgets.QLineEdit(name)
        self.name.textChanged.connect(lambda t: self.save.setEnabled(bool(pf.clean_name(t))))
        self.place = QtWidgets.QLabel()
        change = QtWidgets.QPushButton("変更…")
        change.setAutoDefault(False)
        change.clicked.connect(self._change)
        form = QtWidgets.QFormLayout()
        form.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.addRow("ファイル名", self.name)
        where = QtWidgets.QHBoxLayout()
        where.addWidget(self.place, 1)
        where.addWidget(change)
        form.addRow("保存する場所", where)
        self.save = QtWidgets.QPushButton("保存する")
        self.save.setDefault(True)
        self.save.clicked.connect(self._save)
        cancel = QtWidgets.QPushButton("キャンセル")
        cancel.setAutoDefault(False)
        cancel.clicked.connect(self.reject)
        row = QtWidgets.QHBoxLayout()
        if closing:
            self.discard = QtWidgets.QPushButton("保存しない")
            self.discard.setAutoDefault(False)
            self.discard.clicked.connect(lambda: self._done(DISCARD))
            row.addWidget(self.discard)
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(self.save)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(text)
        layout.addLayout(form)
        layout.addLayout(row)
        self._show_place()
        self.name.selectAll()

    @property
    def path(self) -> Path:
        name = pf.clean_name(self.name.text())
        return self.folder / (name if name.endswith(pf.SUFFIX) else name + pf.SUFFIX)

    def _show_place(self) -> None:
        text = str(self.folder).replace(str(Path.home()), "~", 1)
        self.place.setText(self.place.fontMetrics().elidedText(text, QtCore.Qt.TextElideMode.ElideMiddle, 330))
        self.place.setToolTip(str(self.folder))

    def _change(self) -> None:
        folder = QtWidgets.QFileDialog.getExistingDirectory(
            self, "保存する場所", str(self.folder if self.folder.exists() else Path.home() / "Documents"))
        if folder:
            self.folder = Path(folder)
            self._show_place()

    def _save(self) -> None:
        if self.path.exists() and self.path != self.current and QtWidgets.QMessageBox.question(
                self, "確認", f"「{self.path.stem}」はすでにあります。上書きしますか？") \
                != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self._done(SAVE)

    def _done(self, choice: str) -> None:
        self.result_choice = choice
        self.accept()


class PracticeFiles(QtCore.QObject):
    def __init__(self, window) -> None:
        super().__init__(window)
        self.window, self.practice, self.settings = window, window.practice, window.settings
        self.backups = window.db.parent / "backups"
        self.folder = Path(self.settings.value("saves_folder") or pf.default_folder())
        document = self.settings.value("document")
        self.document: Optional[Path] = Path(document) if document else None
        if self.settings.value("clean_digest") is None and not self.has_work:
            self.mark_clean()

    # --- 今の状態 ---

    @property
    def has_work(self) -> bool:
        return self.practice.session is not None or any(self.window.shape_book.shapes.values())

    def _content(self) -> dict:
        """利用者が変えたもの。これが変わると、保存していない変更があるとみなす。"""
        p, w = self.practice, self.window
        return {"session": p.session.to_dict() if p.session else None,
                "drawings": w.shape_book.to_dict(), "rulebook": p.book.to_dict(), "costs": asdict(p.costs),
                "settings": {k: v for k, v in w.settings_dict().items() if k not in LAYOUT_KEYS}}

    def state(self) -> dict:
        """ファイルに入れる、初期設定から変わったもののすべて。"""
        p, w = self.practice, self.window
        chart = w.chart
        view: dict = {"symbol": w.current.symbol if w.current else "", "next_amount": p.next_amount,
                      "memo": p.panel.memo.text(),
                      "interval": w.interval,
                      "pinned": chart.pinned.isoformat() if chart.pinned else "",
                      "order": [p.order_side, p.panel.quantity.value(), p.order_mode, p.order_lots,
                                p.order_credit]}
        if chart.data:
            x0, x1 = chart.price.viewRange()[0]
            view["range"] = [len(chart.data) - x0, len(chart.data) - x1]  # 最新の足からの本数
        return {**self._content(), "settings": w.settings_dict(), "favorites": w.favorites.symbols, "view": view}

    @property
    def dirty(self) -> bool:
        return pf.digest(self._content()) != self.settings.value("clean_digest")

    def mark_clean(self) -> None:
        self.settings.setValue("clean_digest", pf.digest(self._content()))

    def _set_document(self, path: Optional[Path]) -> None:
        self.document = path
        self.settings.setValue("document", str(path) if path else "")
        if path:
            recent = [str(path)] + [p for p in self._recent() if p != str(path)]
            self.settings.setValue("recent_files", json.dumps(recent[:RECENT], ensure_ascii=False))
        self.show_title()

    def detach(self) -> None:
        """別の練習に移るとき。次に保存するとき、前の練習のファイルを黙って上書きしないように切り離す。"""
        if self.document:
            self._set_document(None)

    def _recent(self) -> List[str]:
        try:
            return [str(p) for p in json.loads(self.settings.value("recent_files") or "[]")]
        except (TypeError, ValueError):
            return []

    def show_title(self) -> None:
        self.window.setWindowTitle((f"{self.document.stem} ― " if self.document else "") + APP_TITLE)

    # --- 保存 ---

    def name(self) -> str:
        s, w = self.practice.session, self.window
        title = s.name if s else w.current.name if w.current else "練習"
        day = s.current[:10] if s else dt.date.today().isoformat()
        return pf.suggest_name(title, day, self.document.stem if self.document else "")

    def save(self, path: Path) -> None:
        pf.write(path, self.state())
        self.mark_clean()
        if path.parent != self.folder:
            self.folder = path.parent
            self.settings.setValue("saves_folder", str(path.parent))
        self._set_document(path)
        self.window.status.setText(f"「{path.stem}」に保存しました。")

    def ask(self, message: str, closing: bool) -> Tuple[str, Optional[Path]]:
        """保存するかどうかを選んでもらう。"""
        dialog = SaveDialog(message, self.name(), self.document.parent if self.document else self.folder,
                            closing, self.document, self.window)
        dialog.exec()
        return dialog.result_choice, dialog.path

    def _settle(self, message: str) -> bool:
        """保存するか捨てるかを決めてもらう。続けてよければ True。"""
        choice, path = self.ask(message, True)
        if choice == SAVE:
            try:
                self.save(path)
            except OSError as e:
                self.practice.warn(f"保存できませんでした: {e}")
                return False
        return choice != CANCEL

    def ask_save(self) -> None:
        choice, path = self.ask("今の状態を、練習のファイルに保存します。", False)
        if choice == SAVE:
            try:
                self.save(path)
            except OSError as e:
                self.practice.warn(f"保存できませんでした: {e}")

    def may_leave(self) -> bool:
        """今の状態から離れてよいか。保存していない変更があれば尋ねる。"""
        return not (self.dirty and self.has_work) or self._settle(
            "今の練習には、保存していない変更があります。保存しますか？")

    def may_close(self) -> bool:
        """アプリを閉じてよいか。"""
        if self.dirty and self.has_work and not self._settle("練習を終わります。今の状態を保存しますか？"):
            return False
        self._reset()  # 続きはファイルから。次の起動では最初の状態で開く
        return True

    def finish_practice(self) -> None:
        """「練習を終了する」。保存するかを尋ねてから、最初の状態に戻す。"""
        p = self.practice
        if p.session is None:
            return
        if not (self._settle("練習を終わります。今の状態を保存しますか？") if self.dirty
                else p._confirm("練習を終了して、保有や資金を最初の状態に戻しますか？")):
            return
        if p.active:
            p.end()
        self._reset()

    def ask_leave(self, symbol) -> str:
        """練習中に別の銘柄を選んだとき。"end" 終了、"pause" 中断、"" 練習を続ける。"""
        p = self.practice
        s = p.session
        box = QtWidgets.QMessageBox(self.window)
        box.setIcon(QtWidgets.QMessageBox.Icon.Question)
        box.setWindowTitle("銘柄の切り替え")
        box.setText(f"{s.code} {s.name} の練習中です。\n練習を終了して、{symbol.code} {symbol.name} を表示しますか？")
        held = "保有が残っているので、終了すると今の終値での損益を記録します。\n" if s.account(p.costs).lots else ""
        box.setInformativeText(f"{held}中断した練習は、「練習」タブの「取引の一覧」から続けられます。")
        role = QtWidgets.QMessageBox.ButtonRole
        end = box.addButton("終了して切り替える", role.AcceptRole)
        pause = box.addButton("中断して切り替える", role.AcceptRole)
        stay = box.addButton("練習を続ける", role.RejectRole)
        box.setDefaultButton(stay)
        box.setEscapeButton(stay)
        box.exec()
        return {end: "end", pause: "pause"}.get(box.clickedButton(), "")

    def leave_for(self, symbol) -> bool:
        """開いている練習を離れて symbol を表示する。練習を続けるなら、何も変えずに False。

        練習の記録は取引の一覧に、図形は銘柄ごとに残る。終わった練習を見ているだけなら、尋ねずに閉じる。
        """
        p = self.practice
        choice = self.ask_leave(symbol) if p.active else "pause"
        if not choice:
            return False
        dirty = self.dirty
        if self.document and dirty and not self._settle("今の練習には、保存していない変更があります。保存しますか？"):
            return False
        if choice == "end":
            p.end()
        self._set_document(None)  # 次の練習で、このファイルを上書きしないように
        self.window.chart.release()
        self.window.current = symbol
        p.close_session()
        if not dirty:
            self.mark_clean()
        return True

    # --- 新しく始める・呼び出す ---

    def _backup(self) -> None:
        if self.has_work:
            pf.backup(self.backups, self.state())

    def _reset(self) -> None:
        """取引と図形のない状態にする。指標やルールなどの設定は引き継ぐ。"""
        self._backup()
        self.window.shape_book.replace({})
        self.window.chart.forget_undo()
        self.window.chart.release()
        self.practice.next_amount = None
        self._set_document(None)
        self.practice.close_session()
        self.mark_clean()

    def new(self) -> None:
        self._reset()
        self.window.search.setFocus()
        self.window.status.setText("銘柄を選び、始めたい日のローソク足を右クリックして「ここを練習開始日とする」を選んでください。")

    def open(self, path: Path) -> None:
        """ファイルの状態に入れ替える。読めないときは ValueError などで、今の状態は変えない。"""
        data = pf.read(path)
        p, w = self.practice, self.window
        session = pr.Session.from_dict(data["session"]) if data.get("session") else None
        book = rl.Rulebook.from_dict(data["rulebook"])
        costs = pr.costs_from_dict(data["costs"])
        drawings = ShapeBook.parse(data["drawings"])
        if session is not None:
            trouble = p.trouble(session)
            if trouble:
                raise ValueError(trouble)
        w.check_settings(data["settings"])
        # ここまでで全部読めたので、入れ替える
        self._backup()
        w.apply_settings(data["settings"])
        p.costs = costs
        pr.save_costs(p.costs_file, costs)
        p.book.merge(book)  # 後から書いたルールやコツは消さない
        rl.save_rulebook(p.book_file, p.book)
        w.favorites.merge(data.get("favorites"))
        w.shape_book.replace(drawings)
        w.chart.release()
        w.chart.forget_undo()
        split = p.split_times(session) if session is not None else None
        if split is not None:
            p.adapt(session)
        aside = session is not None and p.files.put_aside(session, p.adapt)
        if session is not None:
            p.save(session)
        p._open(session)
        self._set_document(path)
        self._restore_view(data.get("view") or {})
        self.mark_clean()
        w.status.setText(f"「{path.stem}」を開きました。"
                         + ("これより先へ進めた記録は、別の練習として「取引の一覧」に残しました。" if aside else "")
                         + (f"株式分割に合わせて、株数を{float(split):g}倍にしました。" if split is not None else ""))

    def _restore_view(self, view: dict) -> None:
        p, w = self.practice, self.window
        symbol = next((s for s in w.symbols if s.symbol == view.get("symbol")), None)
        if view.get("interval") in hr.NAMES and view["interval"] != w.interval:
            w.set_interval(view["interval"])
        other = p.session is not None and view.get("symbol") not in (None, "", p.session.symbol)
        if other:       # 前の版で、練習と違う銘柄を表示して保存したファイル。練習の銘柄を出す
            view = {**view, "range": None, "pinned": ""}
        elif symbol is not None and symbol != w.current:
            w._show(symbol)
            if symbol in w.model.items:
                w._select_row(w.model.items.index(symbol))
        p.next_amount = view.get("next_amount")
        chart = w.chart
        if chart.data and view.get("range"):
            a, b = view["range"]
            chart.price.setXRange(len(chart.data) - a, len(chart.data) - b, padding=0)
        if chart.data and view.get("pinned"):
            chart.pinned = hr.parse(view["pinned"])
            chart._show_pin()
        if p.active and view.get("order"):
            side, qty, mode, lots, *credit = view["order"]
            if qty:
                p.set_order(side, qty, mode, lots, bool(credit and credit[0]))
            p.panel.memo.setText(view.get("memo", ""))

    def try_open(self, path: Path) -> bool:
        try:
            self.open(path)
        except (OSError, ValueError, TypeError, KeyError, AttributeError) as e:
            self.practice.warn(f"「{path.stem}」を開けませんでした。\n{e}")
            return False
        return True

    # --- 選ぶ画面 ---

    def pick(self, resume: bool) -> object:
        s = self.practice.session
        text = None
        if resume and self.dirty and self.has_work:
            text = (f"{s.code} {s.name}", hr.full(s.current)) if s else ("描いた図形", "")
        dialog = StartDialog(pf.listing(self.folder, self._recent()), text, self.window)
        dialog.exec()
        return dialog.choice

    def start(self) -> None:
        """起動したときの画面。開けなければ、もう一度選んでもらう。"""
        while True:
            choice = self.pick(True)
            if choice is None or choice == "resume":
                return
            if not self.may_leave():
                continue
            if choice == "new":
                self.new()
                return
            if self.try_open(choice):
                return

    def ask_new(self) -> None:
        if self.may_leave():
            self.new()

    def ask_open(self) -> None:
        choice = self.pick(False)
        if choice == "new":
            self.ask_new()
        elif choice is not None and self.may_leave():
            self.try_open(choice)
