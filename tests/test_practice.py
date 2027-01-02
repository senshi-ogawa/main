"""練習の口座計算と、画面からの操作のテスト。"""
from __future__ import annotations

import datetime as dt
import json
import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6 import QtCore, QtWidgets
from PySide6.QtTest import QTest

from kabutrainer import drawings as dr
from kabutrainer import practice as pr
from kabutrainer.data.store import Bar, PriceStore, Symbol
from kabutrainer.ui.main_window import MainWindow

D = dt.date
TOYOTA = Symbol("7203.T", "7203", "トヨタ自動車", "プライム", "stock", 100)
OTHER = Symbol("2914.T", "2914", "ＪＴ", "プライム", "stock", 100)
USDJPY = Symbol("USDJPY=X", "USD/JPY", "米ドル/円", "為替", "fx", 1000)


def bars(opens, start=D(2026, 1, 5)):
    """始値の列から、平日の日足を作る。終値は始値+1。"""
    out, d = [], start
    for o in opens:
        while d.weekday() >= 5:
            d += dt.timedelta(days=1)
        out.append(Bar(d, o, o + 2, o - 2, o + 1, 1000))
        d += dt.timedelta(days=1)
    return out


def session(kind="stock", cash=1_000_000, start=D(2026, 1, 5)):
    s = pr.Session("USDJPY=X" if kind == "fx" else "7203.T", "c", "n", kind,
                   1000 if kind == "fx" else 100, start.isoformat(), start.isoformat())
    s.deposit(cash)
    return s


class TestAccount(unittest.TestCase):
    def test_fills_at_next_open_with_fee_and_tax(self):
        costs = pr.Costs(tiers=[[1_000_000, 500]], tax=True, tax_rate=20.0, spreads={})
        b = bars([100, 200, 300, 250])
        s = session()
        day = s.advance(b, 100, "上がりそう", costs)
        self.assertEqual((day.price, day.fill_date, day.rejected), (200, "2026-01-06", ""))
        self.assertEqual(s.account(costs).cash, 1_000_000 - 20_000 - 500)
        s.advance(b, -100, "", costs)
        a = s.account(costs)
        self.assertEqual((a.qty, a.realized, a.fees), (0, 10_000, 1000))
        self.assertEqual(a.tax, (10_000 - 1000) * 0.2)
        self.assertEqual(a.cash, 1_000_000 + 10_000 - 1000 - 1800)

    def test_loss_after_gain_returns_tax(self):
        costs = pr.Costs(tax=True, tax_rate=20.0, spreads={})
        b = bars([100, 100, 200, 200, 150])
        s = session()
        for order in (100, -100, 100, -100):
            s.advance(b, order, "", costs)
        a = s.account(costs)
        self.assertEqual((a.realized, a.tax), (5_000, 1_000))
        self.assertEqual(a.cash, 1_000_000 + 5_000 - 1_000)

    def test_orders_that_cannot_fill_are_rejected(self):
        costs = pr.Costs()
        b = bars([100, 200, 200])
        s = session(cash=10_000)
        self.assertIn("現金", s.advance(b, 100, "", costs).rejected)
        self.assertIn("超えて", s.advance(b, -100, "", costs).rejected)
        self.assertEqual((s.account(costs).cash, s.account(costs).qty), (10_000, 0))
        with self.assertRaises(ValueError):
            session().advance(b, 150, "", costs)

    def test_no_next_day_and_nothing_is_recorded(self):
        s = session()
        s.advance(bars([1, 2]), 0, "", pr.Costs())
        self.assertEqual(s.days[0].action, "何もしない")
        with self.assertRaises(ValueError):
            s.advance(bars([1, 2]), 0, "", pr.Costs())

    def test_fx_short_with_spread_and_leverage_one(self):
        costs = pr.Costs(spreads={"USDJPY=X": 2.0})  # 2銭
        b = bars([150, 150, 140, 140])
        s = session("fx", cash=200_000)
        day = s.advance(b, -1000, "", costs)
        self.assertAlmostEqual(day.price, 149.99)
        self.assertAlmostEqual(s.account(costs).cash, 200_000)  # 建てても現金は動かない
        s.advance(b, 1000, "", costs)
        self.assertAlmostEqual(s.account(costs).realized, 1000 * (149.99 - 140.01))
        self.assertIn("レバレッジ", s.advance(b, 2000, "", costs).rejected)

    def test_partial_sell_takes_oldest_first(self):
        s = session()
        b = bars([100, 100, 200, 300, 300])
        for order in (100, 100, -100):
            s.advance(b, order, "", pr.Costs())
        a = s.account(pr.Costs())
        self.assertEqual((a.qty, a.avg, a.realized), (100, 200, 20_000))

    def test_fee_table_and_save_round_trip(self):
        costs = pr.Costs(tiers=pr.FEE_PRESETS["楽天証券 超割コース（現物・参考値）"])
        self.assertEqual([costs.fee(x) for x in (1, 50_000, 50_001, 2_000_000)], [55, 55, 275, 535])
        s = session()
        s.advance(bars([1, 2]), 100, "メモ", costs)
        self.assertEqual(pr.Session.from_dict(json.loads(json.dumps(s.to_dict()))), s)
        with self.assertRaises(ValueError):
            pr.Session.from_dict({**s.to_dict(), "id": "../x"})


class TestPracticeScreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Path(self.tmp.name) / "p.sqlite3"
        with PriceStore(self.db) as s:
            s.sync_symbols([TOYOTA, OTHER], "stock")
            s.sync_symbols([USDJPY], "fx")
            for sym in (TOYOTA, OTHER, USDJPY):
                s.write_bars(sym.symbol, bars([100 + i for i in range(200)]))
        self.open()

    def open(self):
        self.win = MainWindow(self.db)
        self.win.documents.ask = lambda message, closing: ("discard", None)  # 確認の画面で止まらないようにする
        self.win.show()
        self.warnings = []
        self.win.practice.warn = self.warnings.append
        self.app.processEvents()

    def tearDown(self):
        self.win.close()
        self.tmp.cleanup()

    def pick(self, code):
        self.win.search.setText(code)
        self.win.search.returnPressed.emit()
        self.win.search.clear()

    def start(self):
        self.pick("7203")
        self.win.practice.start(bars([0] * 100)[-1].date, 1_000_000)
        self.app.processEvents()

    def key(self, key):
        QTest.keyClick(self.win.chart, key)
        self.app.processEvents()

    def test_future_is_hidden_for_every_symbol(self):
        self.start()
        self.assertEqual(len(self.win.chart.data), 100)
        row = self.win.model.items.index(OTHER)
        self.assertEqual(self.win.model.index(row, 2).data(), "200.0")  # 100本目の終値
        self.win._show(OTHER)
        self.assertEqual(len(self.win.chart.data), 100)
        self.win.chart.show_period("すべて")
        self.win.practice.next_day()  # 練習中の銘柄に戻って1日進む
        self.assertEqual(self.win.current.symbol, "7203.T")
        self.assertEqual(len(self.win.chart.data), 101)

    def choose_other(self, answer):
        """練習中に一覧で別の銘柄を選び、尋ねられたら answer と答える。尋ねられた回数を返す。"""
        asked = []
        self.win.documents.ask_leave = lambda symbol: asked.append(symbol) or answer
        self.pick("2914")
        self.app.processEvents()
        return len(asked)

    def test_another_symbol_asks_first_and_everything_follows(self):
        self.start()
        win, p = self.win, self.win.practice
        p.add_order(1)
        p.next_day()
        session = p.session
        win.shape_book.set("7203.T", [dr.Shape(dr.HLINE, [(session.current_date, 100.0)])])
        self.assertEqual(self.choose_other(""), 1)                      # 続ける
        self.assertEqual((win.current.symbol, p.session), ("7203.T", session))
        self.assertEqual(win.model.items[win.list.currentIndex().row()].symbol, "7203.T")
        self.assertEqual(self.choose_other("pause"), 1)                 # 中断
        self.assertEqual(win.current, OTHER)
        self.assertIsNone(p.session)
        self.assertIn(OTHER.name, win.title.text())
        self.assertNotIn("7203", p.panel.summary.text())
        self.assertIn("練習を始めると", p.panel.position.text())
        self.assertEqual(p.panel.history.topLevelItemCount(), 0)
        self.assertIs(p.outlook_data[0], win.chart.data)                # 見通しと節目は、出ている足から
        self.assertTrue(win.shape_book.get("7203.T"))                   # 図形は消えない
        again = next(s for s in p.files.load_all() if s.id == session.id)
        self.assertFalse(again.ended)
        p._open(again)                                                  # 取引の一覧から続ける
        self.assertEqual(win.current.symbol, "7203.T")
        self.assertEqual(self.choose_other("end"), 1)                   # 終了
        self.assertEqual((win.current, p.session), (OTHER, None))
        ended = next(s for s in p.files.load_all() if s.id == session.id)
        self.assertTrue(ended.ended)
        p._open(ended)                                                  # 終わった練習なら尋ねずに閉じる
        self.assertEqual(self.choose_other(""), 0)
        self.assertEqual((win.current, p.session), (OTHER, None))

    def test_leave_dialog_buttons(self):
        self.start()
        for label, answer in (("終了して切り替える", "end"), ("中断して切り替える", "pause"), ("練習を続ける", "")):
            def press():
                box = self.app.activeModalWidget()
                next(b for b in box.buttons() if b.text() == label).click()
            QtCore.QTimer.singleShot(0, press)
            self.assertEqual(self.win.documents.ask_leave(OTHER), answer)

    def test_keys_trade_and_memo(self):
        self.start()
        panel = self.win.practice.panel
        self.key(QtCore.Qt.Key.Key_B)
        self.key(QtCore.Qt.Key.Key_B)
        self.assertEqual(panel.quantity.value(), 200)
        self.key(QtCore.Qt.Key.Key_S)
        self.assertEqual((panel.quantity.value(), self.win.practice.order_side), (100, -1))
        self.key(QtCore.Qt.Key.Key_Escape)
        self.assertEqual(panel.quantity.value(), 0)
        self.key(QtCore.Qt.Key.Key_B)
        self.key(QtCore.Qt.Key.Key_M)
        self.assertTrue(panel.memo.hasFocus())
        QTest.keyClicks(panel.memo, "bs")  # 入力中の文字は注文にならない
        QTest.keyClick(panel.memo, QtCore.Qt.Key.Key_Return)
        self.assertEqual(panel.quantity.value(), 100)
        self.key(QtCore.Qt.Key.Key_Right)
        day = self.win.practice.session.days[-1]
        self.assertEqual((day.order, day.memo, day.price), (100, "bs", 200))
        self.assertEqual(panel.history.topLevelItemCount(), 1)
        self.assertEqual(len(self.win.chart.marks), 1)
        self.assertIn("練習日", self.win.practice_labels[0].text())
        self.win.grab()

    def test_resume_end_export_and_import(self):
        self.start()
        practice = self.win.practice
        practice.add_order(1)
        practice.next_day()
        self.assertEqual(practice.jump(bars([0] * 110)[-1].date), 9)
        practice.deposit(5000)
        self.win.close()
        self.open()
        practice = self.win.practice
        self.assertEqual(len(practice.session.days), 10)
        self.assertEqual(len(self.win.chart.data), 110)
        practice.end()
        self.assertFalse(practice.active)
        self.assertEqual(len(self.win.chart.data), 110)
        self.assertFalse(practice.panel.next.isEnabled())
        s = practice.session
        text = pr.export_text(s, practice.store.bars(s.symbol), practice.costs)
        self.assertTrue(text.startswith("この取引を評価してください。"))
        self.assertIn(f"取引終了日: {s.ended}", text)
        self.assertIn("含み損益: +1,000円", text)  # 200で100株、終値210
        record = Path(self.tmp.name) / "r.json"
        record.write_text(json.dumps(s.to_dict()), encoding="utf-8")
        self.assertEqual(practice.import_records(record, lambda s: False), 0)
        self.assertEqual(practice.import_records(record, lambda s: True), 1)
        practice.close_session()
        self.assertEqual(len(self.win.chart.data), 200)

    def test_start_needs_a_later_day(self):
        self.pick("7203")
        with self.assertRaises(ValueError):
            self.win.practice.start(D(2030, 1, 1), 1000)
        self.assertIsNone(self.win.practice.session)


if __name__ == "__main__":
    unittest.main()
