"""メイン画面。左で銘柄を探し、右にチャートを出す。"""
from __future__ import annotations

import sys
from pathlib import Path
from typing import List, Optional

from PySide6 import QtCore, QtGui, QtWidgets

from ..chart_data import ChartData, price_decimals, search_symbols
from ..data.store import PriceStore, Symbol
from .chart import ChartView

ROOT = Path(__file__).resolve().parents[2]


class SymbolModel(QtCore.QAbstractListModel):
    def __init__(self) -> None:
        super().__init__()
        self.items: List[Symbol] = []

    def set_items(self, items: List[Symbol]) -> None:
        self.beginResetModel()
        self.items = items
        self.endResetModel()

    def rowCount(self, parent=QtCore.QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.items)

    def data(self, index, role=QtCore.Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        s = self.items[index.row()]
        if role == QtCore.Qt.ItemDataRole.DisplayRole:
            return f"{s.code}  {s.name}"
        if role == QtCore.Qt.ItemDataRole.ToolTipRole:
            return "  ".join(t for t in (s.code, s.name, s.market, s.sector) if t)
        return None


class MainWindow(QtWidgets.QMainWindow):
    def __init__(self, db: Path) -> None:
        super().__init__()
        self.db = db
        self.store = PriceStore(db)
        self.symbols: List[Symbol] = []
        self.current: Optional[Symbol] = None
        self.process: Optional[QtCore.QProcess] = None
        self._stopping = False
        self._last_line = ""

        self.setWindowTitle("株取引練習アプリ")
        self.resize(1200, 760)

        self.search = QtWidgets.QLineEdit()
        self.search.setPlaceholderText("コードか銘柄名で検索")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.search.returnPressed.connect(lambda: self._select_row(0))
        self.search.installEventFilter(self)

        self.model = SymbolModel()
        self.list = QtWidgets.QListView()
        self.list.setModel(self.model)
        self.list.setUniformItemSizes(True)
        self.list.selectionModel().currentChanged.connect(self._row_changed)

        self.update_button = QtWidgets.QPushButton("データ更新")
        self.update_button.clicked.connect(self._toggle_update)

        side = QtWidgets.QWidget()
        side_layout = QtWidgets.QVBoxLayout(side)
        side_layout.addWidget(self.search)
        side_layout.addWidget(self.list, 1)
        side_layout.addWidget(self.update_button)

        self.title = QtWidgets.QLabel()
        font = self.title.font()
        font.setPointSizeF(font.pointSizeF() * 1.5)
        font.setBold(True)
        self.title.setFont(font)
        self.title.setTextFormat(QtCore.Qt.TextFormat.PlainText)
        self.chart = ChartView()
        main = QtWidgets.QWidget()
        main_layout = QtWidgets.QVBoxLayout(main)
        main_layout.addWidget(self.title)
        main_layout.addWidget(self.chart, 1)

        splitter = QtWidgets.QSplitter()
        splitter.addWidget(side)
        splitter.addWidget(main)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([260, 940])
        self.setCentralWidget(splitter)

        self.status = QtWidgets.QLabel()
        self.statusBar().addWidget(self.status, 1)
        self.reload()
        self.search.setFocus()

    # --- 銘柄 ---

    def reload(self) -> None:
        """銘柄一覧と、表示中の銘柄のチャートを読み直す。"""
        self.symbols = self.store.symbols()
        keep = self.current.symbol if self.current else None
        self._filter(self.search.text())
        if keep is None:
            self._select_row(0)
        else:
            self._show(next((s for s in self.symbols if s.symbol == keep), self.current))
        if not self.symbols:
            self.title.setText("まだ株価データがありません。左下の「データ更新」を押してください。")

    def _filter(self, text: str) -> None:
        self.model.set_items(search_symbols(self.symbols, text))
        if self.current in self.model.items:  # 絞り込んでも表示中の銘柄の選択を保つ
            self._select_row(self.model.items.index(self.current))

    def _select_row(self, row: int) -> None:
        if row < self.model.rowCount():
            index = self.model.index(row)
            self.list.setCurrentIndex(index)
            self.list.scrollTo(index)

    def _row_changed(self, index: QtCore.QModelIndex, _previous=None) -> None:
        if index.isValid() and self.model.items[index.row()] != self.current:
            self._show(self.model.items[index.row()])

    def _show(self, symbol: Symbol) -> None:
        self.current = symbol
        data = ChartData.from_bars(self.store.bars(symbol.symbol))
        self.title.setText("  ".join(
            t for t in (symbol.code, symbol.name, symbol.market, symbol.sector) if t))
        if data:
            self.chart.set_data(data, price_decimals(symbol, float(data.close[-1])))
        else:
            self.chart.set_data(None)
        if self.process is None:
            last = self.store.last_date(symbol.symbol)
            self.status.setText(f"{len(data):,}日分（最新 {last:%Y/%m/%d}）" if last
                                else "この銘柄の株価データはまだありません")

    def eventFilter(self, obj, event) -> bool:
        if (obj is self.search and event.type() == QtCore.QEvent.Type.KeyPress
                and event.key() == QtCore.Qt.Key.Key_Down):
            self.list.setFocus()
            if not self.list.currentIndex().isValid():
                self._select_row(0)
            return True
        return super().eventFilter(obj, event)

    # --- データ更新 ---
    # 時間がかかり、待ち時間の途中でも止められる必要があるので別プロセスで動かす。

    def _toggle_update(self) -> None:
        if self.process is None:
            self.start_update(["-m", "kabutrainer", "--db", str(self.db), "update"])
        else:
            self.stop_update()

    def start_update(self, args: List[str]) -> None:
        p = QtCore.QProcess(self)
        env = QtCore.QProcessEnvironment.systemEnvironment()
        env.insert("PYTHONUTF8", "1")
        p.setProcessEnvironment(env)
        p.setWorkingDirectory(str(ROOT))
        p.setProcessChannelMode(QtCore.QProcess.ProcessChannelMode.MergedChannels)
        p.readyReadStandardOutput.connect(self._read_progress)
        p.finished.connect(self._update_finished)
        p.errorOccurred.connect(self._update_error)
        self.process = p
        self._stopping = False
        self._last_line = ""
        self.update_button.setText("更新を止める")
        self.status.setText("データを更新しています…")
        p.start(sys.executable, args)

    def stop_update(self) -> None:
        # 銘柄ごとに保存しているので、途中で止めても次回続きから始められる
        if self.process is not None:
            self._stopping = True
            self.process.kill()

    def _read_progress(self) -> None:
        while self.process is not None and self.process.canReadLine():
            line = bytes(self.process.readLine().data()).decode("utf-8", "replace").strip()
            if line:
                self._last_line = line
                self.status.setText(f"更新中: {line}")

    def _update_error(self, error: QtCore.QProcess.ProcessError) -> None:
        if error == QtCore.QProcess.ProcessError.FailedToStart:  # このときは finished が来ない
            self._end_update("データ更新を始められませんでした。")

    def _update_finished(self, code: int, _status=None) -> None:
        self._read_progress()
        if self._stopping:
            self._end_update("更新を止めました。次に更新すると続きから始めます。")
        elif code == 0:
            self._end_update("更新が終わりました。")
        else:
            self._end_update(f"更新が途中で止まりました: {self._last_line}")

    def _end_update(self, message: str) -> None:
        if self.process is not None:
            self.process.deleteLater()
            self.process = None
        self.update_button.setText("データ更新")
        self.reload()
        latest = self.store.latest_date()
        self.status.setText(message + (f"（最新 {latest:%Y/%m/%d}）" if latest else ""))

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if self.process is not None:
            p, self.process = self.process, None
            p.blockSignals(True)
            p.kill()
            p.waitForFinished(3000)
        self.store.close()
        super().closeEvent(event)


def run(db: Path) -> int:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app.setApplicationName("株取引練習アプリ")
    window = MainWindow(db)
    window.show()
    return app.exec()
