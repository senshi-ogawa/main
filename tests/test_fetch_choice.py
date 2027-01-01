"""取得する銘柄の選び方と、進み具合の表示のテスト。"""
from __future__ import annotations

import sqlite3
import tempfile
import time
import unittest
from pathlib import Path

from test_chart import TestWindow, make_bars

import pandas as pd
from PySide6 import QtCore, QtWidgets

from kabutrainer.data import universe as un
from kabutrainer.data.fetch import update_prices
from kabutrainer.data.store import PriceStore, Symbol
from kabutrainer.ui.fetch_dialog import NOTICE, FetchDialog, duration
from kabutrainer.ui.main_window import MainWindow

A = Symbol("7203.T", "7203", "トヨタ自動車", "プライム", "stock", 100, "輸送用機器", "TOPIX Core30")
B = Symbol("4063.T", "4063", "信越化学工業", "プライム", "stock", 100, "化学", "TOPIX Large70")
C = Symbol("4990.T", "4990", "昭和化学工業", "スタンダード", "stock", 100, "化学")
STOCKS = [A, B, C]
FX = [s.symbol for s in un.fx_symbols()]


class TestSelect(unittest.TestCase):
    def test_modes(self):
        every = un.fx_symbols() + STOCKS

        def got(mode, values=(), fx=False):
            return [s for s in un.select(every, {"4990.T"}, mode, values, fx)]

        self.assertEqual(got(un.LARGE), ["7203.T", "4063.T"])
        self.assertEqual(got(un.LARGE, fx=True), FX + ["7203.T", "4063.T"])
        self.assertEqual(got(un.SECTOR, ["化学"]), ["4063.T", "4990.T"])
        self.assertEqual(got(un.MARKET, ["スタンダード"]), ["4990.T"])
        self.assertEqual(got(un.STORED), ["4990.T"])
        self.assertEqual(len(got(un.ALL)), 3)

    def test_jpx_size_is_read(self):
        rows = [{"コード": 7203, "銘柄名": "トヨタ", "市場・商品区分": "プライム（内国株式）",
                 "33業種区分": "輸送用機器", "規模区分": "TOPIX Core30"},
                {"コード": 1, "銘柄名": "小さい", "市場・商品区分": "スタンダード（内国株式）",
                 "33業種区分": "化学", "規模区分": "-"}]
        self.assertEqual([s.size for s in un.parse_jpx_list(pd.DataFrame(rows))], ["TOPIX Core30", ""])

    def test_database_of_the_previous_version_is_upgraded(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "p.sqlite3"
            old = sqlite3.connect(db)
            old.execute("CREATE TABLE symbols (id INTEGER PRIMARY KEY, symbol TEXT NOT NULL UNIQUE,"
                        "code TEXT NOT NULL, name TEXT NOT NULL, market TEXT NOT NULL, kind TEXT NOT NULL,"
                        "unit INTEGER NOT NULL, sector TEXT NOT NULL DEFAULT '', active INTEGER NOT NULL DEFAULT 1)")
            old.execute("INSERT INTO symbols VALUES(1,'7203.T','7203','トヨタ自動車','プライム','stock',100,'',1)")
            old.commit()
            old.close()
            with PriceStore(db) as store:
                self.assertEqual(store.symbols()[0].size, "")
                store.write_bars("7203.T", make_bars(3))
                store.sync_symbols(STOCKS, "stock")
                self.assertEqual({s.symbol: s.size for s in store.symbols()}["7203.T"], "TOPIX Core30")
                self.assertEqual((store.stored(), len(store.bars("7203.T"))), ({"7203.T"}, 3))

    def test_every_symbol_is_counted_once(self):
        """途中で株式分割が見つかって取り直す銘柄も、1回だけ数える。"""
        def frame(closes, split=0.0):
            index = pd.date_range("2024-01-01", periods=len(closes))
            return pd.DataFrame({"open": closes, "high": closes, "low": closes, "close": closes,
                                 "volume": 1, "splits": [0.0] * (len(closes) - 1) + [split]}, index=index)

        class Fake:
            def download(self, symbol, start):
                return frame([1.0] * 9 if symbol == "4063.T" else [5.0] * 9)

        with tempfile.TemporaryDirectory() as tmp, PriceStore(Path(tmp) / "p.sqlite3") as store:
            store.sync_symbols(STOCKS, "stock")
            store.write_bars("7203.T", make_bars(5))  # 終値が違うので取り直しになる
            seen = []
            r = update_prices(store, [s.symbol for s in STOCKS], Fake(), pause=0, progress=lambda m: None,
                              counted=lambda done, total: seen.append((done, total)))
            self.assertEqual(r.refetched, 1)
        self.assertEqual(seen, [(1, 3), (2, 3), (3, 3)])


class TestFetchScreen(TestWindow):
    def dialog(self, choice=None, stored=(), symbols=STOCKS + un.fx_symbols()):
        d = FetchDialog(symbols, stored, choice or {})
        self.addCleanup(d.deleteLater)
        return d

    def test_first_time_offers_large_stocks_with_one_button(self):
        d = self.dialog(symbols=[])
        self.assertEqual(d.mode, un.LARGE)
        self.assertTrue(d.start.isEnabled())
        self.assertIn("110銘柄、約2分", d.amount.text())
        self.assertFalse(d.modes[un.SECTOR].isEnabled())
        self.assertEqual(d.arguments(), ["--mode", "large", "--fx"])
        self.assertTrue(any(NOTICE in w.text() for w in d.findChildren(QtWidgets.QLabel)))
        d.set_symbols(STOCKS + un.fx_symbols())   # 一覧が届いた
        self.assertTrue(d.modes[un.SECTOR].isEnabled())
        self.assertIn("12銘柄", d.amount.text())

    def test_sector_and_single_stock_modes(self):
        d = self.dialog()
        d.modes[un.SECTOR].setChecked(True)
        self.assertFalse(d.start.isEnabled())
        on = QtCore.Qt.CheckState.Checked
        d.sectors.item(0).setCheckState(on)
        self.assertEqual(d.arguments(), ["--mode", "sector", "--values", "化学", "--fx"])
        d.modes[un.PICK].setChecked(True)
        d.fx.setChecked(False)
        d.search.setText("トヨタ")
        self.assertEqual(d.pick.count(), 1)
        d.pick.item(0).setCheckState(on)
        d.search.setText("昭和")
        d.pick.item(0).setCheckState(on)
        self.assertEqual(d.arguments(), ["--symbols", "7203.T,4990.T"])  # 検索を変えても印は残る
        again = self.dialog(d.choice())
        self.assertEqual((again.mode, again.targets()), (un.PICK, ["7203.T", "4990.T"]))
        again.picked_only.setChecked(True)
        self.assertEqual(again.pick.count(), 2)

    def test_defaults_to_refreshing_when_data_exists(self):
        d = self.dialog(stored={"7203.T"})
        self.assertEqual((d.mode, d.arguments()), (un.STORED, ["--mode", "stored", "--fx"]))

    def test_duration(self):
        self.assertEqual([duration(s) for s in (5, 110, 3000, 3600, 5400)],
                         ["1分以内", "約2分", "約50分", "約1時間", "約1時間30分"])

    def test_progress_is_shown_in_percent(self):
        self.win.start_update(["-c", "import time; print('PROGRESS 5 20', flush=True); time.sleep(60)"])
        end = time.time() + 20
        while "25%" not in self.win.progress_text.text() and time.time() < end:
            self.app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 20)
        self.assertEqual(self.win.progress.value(), 25)
        self.assertIn("25%（5/20銘柄）　残り", self.win.progress_text.text())
        self.assertNotIn("PROGRESS", self.win.status.text())
        self.win.stop_update()
        self.wait_update()
        self.assertFalse(self.win.progress.isVisible())

    def test_first_fetch_opens_a_chart_as_soon_as_data_arrives(self):
        with tempfile.TemporaryDirectory() as tmp:
            win = MainWindow(Path(tmp) / "p.sqlite3")
            try:
                win._first_fetch = True
                with PriceStore(win.db) as store:
                    store.sync_symbols(STOCKS, "stock")
                    store.write_bars("4063.T", make_bars(50))
                win._show_progress(1, 3)
                self.assertEqual(win.current, B)
                self.assertEqual(len(win.chart.data), 50)
                win.stored_only.setChecked(True)
                self.assertEqual(win.model.items, [B])
            finally:
                win.close()


# 画面の土台だけを借りる。チャートのテストを二重に走らせない
for _name in [n for n in dir(TestWindow) if n.startswith("test_")]:
    if _name not in TestFetchScreen.__dict__:
        setattr(TestFetchScreen, _name, None)
del TestWindow


if __name__ == "__main__":
    unittest.main()
