"""取得する銘柄を選ぶ画面。初めて使うときの案内も兼ねる。"""
from __future__ import annotations

from collections import Counter
from typing import Collection, List, Sequence

from PySide6 import QtCore, QtWidgets

from ..chart_data import search_symbols
from ..data import universe as un
from ..data.store import Symbol

HOURLY_MB = (0.3, 1.0)  # 1時間足の大きさの実測。株と為替
SECONDS_EACH = 1.0   # 1銘柄にかかる時間の実測 (3,122銘柄の中央値)
ROLE = QtCore.Qt.ItemDataRole.UserRole
NOTICE = ("株価は Yahoo Finance から、yfinance という非公式の方法で取得します。個人の練習用に使い、"
          "取得したデータを配ったり公開したりしないでください。データには誤りや欠けが含まれることがあります。"
          "実際の売買の判断に使う場合も含めて、ご自身の責任でお使いください。")
MODES = (
    (un.LARGE, "代表的な大型株（100銘柄）", "TOPIX100 に選ばれている、規模の大きい銘柄です。初めての方におすすめです。"),
    (un.SECTOR, "業種で選ぶ", "選んだ業種の銘柄をまとめて取得します。"),
    (un.PICK, "銘柄を1つずつ選ぶ", "コードか銘柄名で探して、印を付けます。"),
    (un.MARKET, "市場で選ぶ", "プライムかスタンダードをまとめて取得します。"),
    (un.STORED, "取得済みの銘柄を最新にする", "前に取得した銘柄に、新しい日の分を足します。"),
    (un.ALL, "すべての銘柄", "プライムとスタンダードの全銘柄です。"),
)


def duration(seconds: float) -> str:
    if seconds < 60:
        return "1分以内"
    minutes = round(seconds / 60)
    if minutes < 60:
        return f"約{minutes}分"
    return f"約{minutes // 60}時間" + (f"{minutes % 60}分" if minutes % 60 else "")


class CheckList(QtWidgets.QListWidget):
    """印を付けて選ぶ一覧。行のどこを押しても印が切り替わる。"""

    changed = QtCore.Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        self.setUniformItemSizes(True)
        self.itemChanged.connect(lambda _: self.changed.emit())
        self.itemClicked.connect(self._clicked)
        self._before = None
        self.itemPressed.connect(lambda item: setattr(self, "_before", item.checkState()))

    def _clicked(self, item) -> None:
        if item.checkState() == self._before:  # 四角の外を押したとき
            on = QtCore.Qt.CheckState.Checked
            item.setCheckState(QtCore.Qt.CheckState.Unchecked if self._before == on else on)

    def fill(self, rows: Sequence[tuple], checked: Collection[str]) -> None:
        self.blockSignals(True)
        self.clear()
        for value, text in rows:
            item = QtWidgets.QListWidgetItem(text)
            item.setData(ROLE, value)
            item.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.CheckState.Checked if value in checked
                               else QtCore.Qt.CheckState.Unchecked)
            self.addItem(item)
        self.blockSignals(False)
        self.changed.emit()

    def values(self) -> List[str]:
        items = (self.item(n) for n in range(self.count()))
        return [i.data(ROLE) for i in items if i.checkState() == QtCore.Qt.CheckState.Checked]


class FetchDialog(QtWidgets.QDialog):
    def __init__(self, symbols: Sequence[Symbol], stored: Collection[str], choice: dict,
                 parent=None) -> None:
        super().__init__(parent)
        self.stored = set(stored)
        self.setWindowTitle("株価データの取得")
        self.resize(560, 640)
        layout = QtWidgets.QVBoxLayout(self)
        head = QtWidgets.QLabel(
            "<b>取得する銘柄を選んで「取得を始める」を押してください。</b><br>" +
            ("銘柄が少ないほど早く終わります。取得中もアプリは使えます。" if self.stored else
             "練習を始めるには、まず株価データが必要です。あとからいつでも銘柄を足せます。"))
        head.setWordWrap(True)
        layout.addWidget(head)

        self.modes = {}
        for mode, name, tip in MODES:
            button = QtWidgets.QRadioButton(name)
            button.setToolTip(tip)
            button.toggled.connect(self._changed)
            layout.addWidget(button)
            self.modes[mode] = button
        self.tip = QtWidgets.QLabel()
        self.tip.setStyleSheet("color:#555;")
        layout.addWidget(self.tip)

        self.sectors, self.markets, self.pick = CheckList(), CheckList(), CheckList()
        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("コードか銘柄名で検索")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.picked_only = QtWidgets.QCheckBox("選んだ銘柄だけ表示")
        self.picked_only.toggled.connect(lambda _: self._filter())
        pick_page = QtWidgets.QWidget()
        column = QtWidgets.QVBoxLayout(pick_page)
        column.setContentsMargins(0, 0, 0, 0)
        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.search, 1)
        row.addWidget(self.picked_only)
        column.addLayout(row)
        column.addWidget(self.pick)
        self.stack = QtWidgets.QStackedWidget()
        self.pages = {un.SECTOR: self.sectors, un.MARKET: self.markets, un.PICK: pick_page}
        self.blank = QtWidgets.QWidget()
        for page in (self.blank, *self.pages.values()):
            self.stack.addWidget(page)
        layout.addWidget(self.stack, 1)
        for box in (self.sectors, self.markets, self.pick):
            box.changed.connect(self._changed)

        self.fx = QtWidgets.QCheckBox(f"為替（米ドル/円など{len(un.FX_PAIRS)}ペア）も取得する")
        self.fx.toggled.connect(self._changed)
        layout.addWidget(self.fx)
        self.hourly = QtWidgets.QCheckBox("1時間足も取得する（直近の約3年分）")
        self.hourly.setToolTip("付けなくても、チャートで「1時間足」を押すと、その銘柄の分だけを取得します。")
        self.hourly.toggled.connect(self._changed)
        layout.addWidget(self.hourly)
        self.amount = QtWidgets.QLabel()
        font = self.amount.font()
        font.setBold(True)
        self.amount.setFont(font)
        layout.addWidget(self.amount)
        note = QtWidgets.QLabel("<b>ご利用の前に</b><br>" + NOTICE)
        note.setWordWrap(True)
        note.setStyleSheet("background:#f4f4f4; color:#333; padding:8px; border-radius:4px;")
        layout.addWidget(note)
        buttons = QtWidgets.QDialogButtonBox()
        self.start = buttons.addButton("取得を始める", QtWidgets.QDialogButtonBox.ButtonRole.AcceptRole)
        buttons.addButton("あとで" if not self.stored else "キャンセル",
                          QtWidgets.QDialogButtonBox.ButtonRole.RejectRole)
        self.start.setDefault(True)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._choice = choice
        self.set_symbols(symbols)
        mode = choice.get("mode")
        if mode not in self.modes or (mode == un.STORED and not self.stored):
            mode = un.STORED if self.stored else un.LARGE
        self.modes[un.STORED].setEnabled(bool(self.stored))
        self.fx.setChecked(bool(choice.get("fx", True)))
        self.hourly.setChecked(bool(choice.get("hourly", False)))
        self.modes[mode].setChecked(True)

    def set_symbols(self, symbols: Sequence[Symbol], loading: bool = True) -> None:
        """銘柄一覧を入れる。まだなければ、大型株とすべて以外は選べない。"""
        self.symbols = list(symbols)
        self.stocks = [s for s in self.symbols if s.kind == "stock"]
        self.ready = any(s.size for s in self.stocks)
        self.loading = loading and not self.ready
        values = {k: set(self._choice.get(k, ())) for k in (un.SECTOR, un.MARKET, un.PICK)}
        sectors = Counter(s.sector for s in self.stocks if s.sector)
        self.sectors.fill([(k, f"{k}（{n}銘柄）") for k, n in sectors.most_common()], values[un.SECTOR])
        markets = Counter(s.market for s in self.stocks)
        self.markets.fill([(k, f"{k}（{n:,}銘柄）") for k, n in markets.most_common()], values[un.MARKET])
        self.chosen = values[un.PICK] & {s.symbol for s in self.stocks}
        self._filter()
        for mode in self.pages:
            self.modes[mode].setEnabled(bool(self.stocks))
        self._changed()

    def _filter(self, _text: str = "") -> None:
        """検索で隠れた銘柄の印も覚えておく。"""
        rows = search_symbols(self.stocks, self.search.text())
        if self.picked_only.isChecked():
            rows = [s for s in rows if s.symbol in self.chosen]
        self._filling = True
        self.pick.fill([(s.symbol, f"{s.code}　{s.name}　{s.sector}") for s in rows], self.chosen)
        self._filling = False

    _filling = False

    @property
    def mode(self) -> str:
        return next((m for m, b in self.modes.items() if b.isChecked()), un.LARGE)

    def choice(self) -> dict:
        """次に開いたときのために覚える内容。"""
        return {"mode": self.mode, "fx": self.fx.isChecked(), "hourly": self.hourly.isChecked(),
                un.SECTOR: self.sectors.values(),
                un.MARKET: self.markets.values(), un.PICK: sorted(self.chosen)}

    def targets(self) -> List[str]:
        return un.select(self.symbols, self.stored, self.mode,
                         self.choice().get(self.mode, ()), self.fx.isChecked())

    def arguments(self) -> List[str]:
        """update コマンドに渡す引数。"""
        hourly = ["--hourly"] if self.hourly.isChecked() else []
        if self.mode == un.PICK:
            return ["--symbols", ",".join(self.targets())] + hourly
        out = ["--mode", self.mode]
        if self.mode in (un.SECTOR, un.MARKET):
            out += ["--values", ",".join(self.choice()[self.mode])]
        return out + (["--fx"] if self.fx.isChecked() else []) + hourly

    def _changed(self, *_args) -> None:
        if not hasattr(self, "chosen"):
            return
        if not self._filling:
            shown = {self.pick.item(n).data(ROLE) for n in range(self.pick.count())}
            self.chosen = (self.chosen - shown) | set(self.pick.values())
        mode = self.mode
        self.tip.setText(next(tip for m, _, tip in MODES if m == mode))
        self.stack.setCurrentWidget(self.pages.get(mode, self.blank))
        if mode in (un.LARGE, un.ALL) and not self.ready:
            # 一覧がまだなくても、取得を始めれば一覧から順に取る
            count = (100 if mode == un.LARGE else 3100) + (len(un.FX_PAIRS) if self.fx.isChecked() else 0)
        else:
            picked = un.select(self.symbols, self.stored, mode, self.choice().get(mode, ()))
            count = len(self.targets()) if picked else 0
        text = f"{count:,}銘柄、{duration(count * SECONDS_EACH * (2 if self.hourly.isChecked() else 1))}" if count else "銘柄を選んでください"
        if count and self.hourly.isChecked():
            pairs = min(count, len(un.FX_PAIRS)) if self.fx.isChecked() else 0
            size = (count - pairs) * HOURLY_MB[0] + pairs * HOURLY_MB[1]
            text += f"（1時間足の保存に約{size / 1000:.1f}GB）" if size >= 1000 else f"（1時間足の保存に約{max(1, round(size))}MB）"
        if not self.stocks:
            text += "　（銘柄一覧を読み込んでいます…）" if self.loading else \
                "　（銘柄一覧を読み込めませんでした。接続を確認してください）"
        self.amount.setText(text)
        self.start.setEnabled(count > 0)
