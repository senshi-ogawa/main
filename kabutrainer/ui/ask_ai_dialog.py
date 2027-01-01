"""撮ったチャートと質問文を、別に開いているAIへ渡す画面。アプリから外へは送らない。"""
from __future__ import annotations

import datetime as dt
from pathlib import Path
from typing import Callable, Optional

from PySide6 import QtCore, QtGui, QtWidgets

from ..ask_ai import QUESTIONS
from ..practice_file import clean_name


class Shot(QtWidgets.QLabel):
    """撮った画像。ドラッグすると、画像のファイルとしてAIアプリへ渡せる。"""

    def __init__(self, file: Callable[[], Optional[Path]]) -> None:
        super().__init__()
        self.file = file
        self.image = QtGui.QPixmap()
        self._press: Optional[QtCore.QPoint] = None
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("background:white; border:1px solid #999;")
        self.setCursor(QtCore.Qt.CursorShape.OpenHandCursor)
        self.setToolTip("AIアプリの入力欄へドラッグできます")
        self.setMinimumSize(420, 260)

    def show_image(self, image: QtGui.QPixmap) -> None:
        self.image = image
        self._fit()

    def _fit(self) -> None:
        ratio = self.devicePixelRatioF()
        small = self.image.scaled((self.size() - QtCore.QSize(6, 6)) * ratio, QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                                  QtCore.Qt.TransformationMode.SmoothTransformation)
        small.setDevicePixelRatio(ratio)
        self.setPixmap(small)

    def resizeEvent(self, ev) -> None:
        super().resizeEvent(ev)
        if not self.image.isNull():
            self._fit()

    def sizeHint(self) -> QtCore.QSize:
        return QtCore.QSize(560, 400)  # 画像の大きさで画面が広がらないようにする

    def mime(self) -> Optional[QtCore.QMimeData]:
        path = self.file()
        if path is None:
            return None
        data = QtCore.QMimeData()
        data.setUrls([QtCore.QUrl.fromLocalFile(str(path))])
        return data

    def mousePressEvent(self, ev) -> None:
        self._press = ev.position().toPoint()

    def mouseMoveEvent(self, ev) -> None:
        if self._press is None or (ev.position().toPoint() - self._press).manhattanLength() \
                < QtWidgets.QApplication.startDragDistance():
            return
        self._press = None
        data = self.mime()
        if data is not None:
            drag = QtGui.QDrag(self)
            drag.setMimeData(data)
            drag.setPixmap(self.pixmap().scaledToWidth(int(200 * self.devicePixelRatioF())))
            drag.exec(QtCore.Qt.DropAction.CopyAction)


class AskAiDialog(QtWidgets.QDialog):
    """shoot(伏せるか) が画像を、make(選んだ質問, 追加の質問, 伏せるか, 数字, 建玉と手法) が文章を返す。"""

    def __init__(self, folder: Path, name: str, practicing: bool, shoot: Callable, make: Callable, settings, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("撮影してAIに聞く")
        self.resize(1040, 720)
        self.folder, self.name, self.shoot, self.make, self.settings = folder, name, shoot, make, settings
        self.saved: Optional[Path] = None
        self.shot = Shot(self.save)
        chosen = str(settings.value("ai_questions") or "situation").split(",")
        self.questions = {}
        ask = QtWidgets.QGroupBox("聞くこと")
        column = QtWidgets.QVBoxLayout(ask)
        for key, (label, _text) in QUESTIONS.items():
            box = self.questions[key] = QtWidgets.QCheckBox(label)
            box.setChecked(key in chosen)
            column.addWidget(box)
        self.extra = QtWidgets.QPlainTextEdit()
        self.extra.setPlaceholderText("ほかに聞きたいこと（例：この停滞はどちらに抜けやすい？）")
        self.extra.setMaximumHeight(60)
        column.addWidget(self.extra)
        give = QtWidgets.QGroupBox("渡すもの")
        column = QtWidgets.QVBoxLayout(give)
        self.hidden = QtWidgets.QCheckBox("銘柄名と日付を伏せる（AIがその後の値動きを知っていることがあるため）")
        self.numbers = QtWidgets.QCheckBox("直近60日の株価の数字も付ける（画像だけより正確に読めます）")
        self.position = QtWidgets.QCheckBox("今の建玉と、手法の型も付ける")
        self.hidden.setChecked(practicing)
        self.numbers.setChecked(True)
        self.position.setChecked(practicing)
        self.position.setVisible(practicing)
        for box in (self.hidden, self.numbers, self.position):
            column.addWidget(box)
        self.text = QtWidgets.QPlainTextEdit()
        self.text.setReadOnly(True)
        self.state = QtWidgets.QLabel("①と②を、AIアプリの同じ入力欄に貼り付けてください。画像はドラッグでも渡せます。")
        self.state.setWordWrap(True)
        row = QtWidgets.QHBoxLayout()
        for name_, slot in (("① 画像をコピー", self.copy_image), ("② 質問文をコピー", self.copy_text),
                            ("画像を保存", self.save_image), ("閉じる", self.accept)):
            b = QtWidgets.QPushButton(name_)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _=False, f=slot: f())
            row.addWidget(b)
        left, right = QtWidgets.QVBoxLayout(), QtWidgets.QVBoxLayout()
        left.addWidget(self.shot, 1)
        left.addWidget(give)
        right.addWidget(ask)
        right.addWidget(QtWidgets.QLabel("質問文"))
        right.addWidget(self.text, 1)
        body = QtWidgets.QHBoxLayout()
        body.addLayout(left, 3)
        body.addLayout(right, 2)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addLayout(body, 1)
        layout.addWidget(self.state)
        layout.addLayout(row)
        for box in (*self.questions.values(), self.numbers, self.position):
            box.toggled.connect(lambda _: self.update_text())
        self.extra.textChanged.connect(self.update_text)
        self.hidden.toggled.connect(lambda _: self.update_image())
        self.update_image()

    def update_image(self) -> None:
        self.saved = None
        self.shot.show_image(self.shoot(self.hidden.isChecked()))
        self.update_text()

    def update_text(self) -> None:
        chosen = [key for key, box in self.questions.items() if box.isChecked()]
        self.settings.setValue("ai_questions", ",".join(chosen) or "none")
        self.text.setPlainText(self.make(chosen, self.extra.toPlainText(), self.hidden.isChecked(),
                                         self.numbers.isChecked(), self.position.isChecked()))

    def copy_image(self) -> None:
        QtWidgets.QApplication.clipboard().setPixmap(self.shot.image)
        self.state.setText("画像をコピーしました。AIアプリの入力欄に貼り付けてから、「② 質問文をコピー」を押してください。")

    def copy_text(self) -> None:
        QtWidgets.QApplication.clipboard().setText(self.text.toPlainText())
        self.state.setText("質問文をコピーしました。画像と同じ入力欄に貼り付けて、送ってください。")

    def save(self) -> Optional[Path]:
        """画像をファイルにする。同じ画像は1度だけ保存する。"""
        if self.saved is None or not self.saved.exists():
            title = "チャート" if self.hidden.isChecked() else self.name  # ファイル名からも分からないようにする
            path = self.folder / clean_name(f"{title} 撮影{dt.datetime.now():%Y%m%d-%H%M%S}.png")
            try:
                self.folder.mkdir(parents=True, exist_ok=True)
                if not self.shot.image.save(str(path), "PNG"):
                    raise OSError("画像を書き込めませんでした")
            except OSError as e:
                self.state.setText(f"保存できませんでした: {e}")
                return None
            self.saved = path
        return self.saved

    def save_image(self) -> None:
        path = self.save()
        if path:
            self.state.setText(f"保存しました: {path}")
