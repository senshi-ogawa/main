"""チャート計算と画面のテスト。画面は表示せずに動かす。"""
from __future__ import annotations

import datetime as dt
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
from PySide6 import QtCore, QtGui, QtWidgets

from kabutrainer import chart_data as cd
from kabutrainer.data.store import Bar, PriceStore, Symbol
from kabutrainer.ui.main_window import MainWindow

D = dt.date
TOYOTA = Symbol("7203.T", "7203", "トヨタ自動車", "プライム", "stock", 100)
JT = Symbol("2914.T", "2914", "ＪＴ", "プライム", "stock", 100)
EMPTY = Symbol("9999.T", "9999", "データなし", "スタンダード", "stock", 100)
USDJPY = Symbol("USDJPY=X", "USD/JPY", "米ドル/円", "為替", "fx", 1000)


def make_bars(n, volume=1000, base=100.0):
    out, d = [], D(2024, 1, 1)
    while len(out) < n:
        if d.weekday() < 5:
            c = base + len(out) % 7
            out.append(Bar(d, c - 1, c + 2, c - 2, c, volume))
        d += dt.timedelta(days=1)
    return out


class TestChartData(unittest.TestCase):
    def test_moving_average(self):
        got = cd.moving_average(np.array([1.0, 2, 3, 4, 5]), 3)
        self.assertTrue(np.isnan(got[:2]).all())
        np.testing.assert_allclose(got[2:], [2, 3, 4])

    def test_moving_average_with_too_few_bars(self):
        self.assertTrue(np.isnan(cd.moving_average(np.array([1.0, 2]), 5)).all())

    def test_clip_includes_partly_visible_bars_and_stays_inside(self):
        data = cd.ChartData.from_bars(make_bars(10))
        self.assertEqual(data.clip(2.0, 4.0), (2, 5))
        self.assertEqual(data.clip(2.6, 4.4), (3, 5))
        self.assertEqual(data.clip(-5, 100), (0, 10))
        self.assertEqual(data.clip(50, 60), (50, 50))

    def test_value_range_ignores_nan(self):
        lo, hi = cd.value_range([np.array([np.nan, 10.0, 20.0, 99.0])], 0, 3, margin=0.1)
        self.assertAlmostEqual(lo, 9)
        self.assertAlmostEqual(hi, 21)
        self.assertIsNone(cd.value_range([np.array([np.nan])], 0, 1))

    def test_date_ticks_get_coarser_as_range_grows(self):
        dates = [b.date for b in make_bars(1000)]
        self.assertEqual(cd.date_ticks(dates, 0, 5, 10)[0], (1, "1/2"))
        months = cd.date_ticks(dates, 0, 120, 8)
        self.assertEqual(months[0], (23, "2024/2"))
        years = cd.date_ticks(dates, 0, 1000, 5)
        self.assertEqual([t for _, t in years], ["2025年", "2026年", "2027年"])

    def test_search(self):
        symbols = [JT, TOYOTA, USDJPY]
        for query, want in (("7203", TOYOTA), ("とよた", TOYOTA), ("jt", JT),
                            ("usdjpy", USDJPY), ("ドル", USDJPY)):
            self.assertEqual(cd.search_symbols(symbols, query), [want], query)
        self.assertEqual(cd.search_symbols(symbols, " "), symbols)
        self.assertEqual(cd.search_symbols(symbols, "存在しない"), [])


class TestWindow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        db = Path(self.tmp.name) / "p.sqlite3"
        with PriceStore(db) as s:
            s.sync_symbols([JT, TOYOTA, EMPTY], "stock")
            s.sync_symbols([USDJPY], "fx")
            s.write_bars("2914.T", make_bars(300))
            s.write_bars("7203.T", make_bars(3))
            s.write_bars("USDJPY=X", make_bars(200, volume=0))
        self.win = MainWindow(db)
        self.win.show()
        self.app.processEvents()

    def tearDown(self):
        self.win.close()
        self.tmp.cleanup()

    def pick(self, query):
        self.win.search.setText(query)
        self.win.search.returnPressed.emit()
        self.win.grab()  # 実際に描画させる
        self.app.processEvents()

    def wait_update(self):
        end = time.time() + 20
        while self.win.process is not None and time.time() < end:
            self.app.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 50)
        self.assertIsNone(self.win.process)

    def test_opens_with_first_symbol_and_recent_bars(self):
        self.assertEqual(self.win.current, JT)
        x0, x1 = self.win.chart.price.viewRange()[0]
        self.assertAlmostEqual(x1 - x0, 120, delta=1)
        self.assertGreater(x1, 299)

    def test_switching_symbols(self):
        self.pick("7203")
        self.assertEqual(self.win.current, TOYOTA)
        self.assertTrue(self.win.chart.has_volume)
        self.pick("usd")
        self.assertFalse(self.win.chart.has_volume)
        self.assertTrue(self.win.chart.price.getAxis("bottom").isVisible())
        self.assertNotIn("出来高", self.win.chart.info.text())
        self.pick("9999")
        self.assertIsNone(self.win.chart.data)
        self.pick("2914")
        self.assertEqual(len(self.win.chart.data), 300)
        self.assertTrue(self.win.chart.has_volume)
        self.assertFalse(self.win.chart.price.getAxis("bottom").isVisible())

    def test_y_axis_follows_visible_range(self):
        with PriceStore(self.win.db) as s:
            s.write_bars("2914.T", [Bar(D(2024, 1, 1), 5000, 5000, 5000, 5000, 1)])
        self.win.reload()
        chart = self.win.chart
        self.assertLess(chart.price.viewRange()[1][1], 200)
        chart.price.setXRange(0, 50, padding=0)
        self.assertGreater(chart.price.viewRange()[1][1], 5000)

    def test_wheel_zooms_and_sideways_swipe_pans(self):
        vp = self.win.chart.graphics.viewport()
        pos = QtCore.QPointF(300, 200)
        box = self.win.chart.price.getViewBox()

        def wheel(dx, dy):
            x0, x1 = box.viewRange()[0]
            self.app.sendEvent(vp, QtGui.QWheelEvent(
                pos, QtCore.QPointF(vp.mapToGlobal(pos)), QtCore.QPoint(), QtCore.QPoint(dx, dy),
                QtCore.Qt.MouseButton.NoButton, QtCore.Qt.KeyboardModifier.NoModifier,
                QtCore.Qt.ScrollPhase.NoScrollPhase, False))
            y0, y1 = box.viewRange()[0]
            return x0, x1, y0, y1

        x0, x1, y0, y1 = wheel(0, 120)
        self.assertLess(y1 - y0, x1 - x0)
        x0, x1, y0, y1 = wheel(120, 0)
        self.assertAlmostEqual(y1 - y0, x1 - x0)
        self.assertLess(y0, x0)

    def test_filter_keeps_current_symbol(self):
        self.win.search.setText("トヨタ")
        self.assertEqual(self.win.current, JT)
        self.assertEqual(self.win.model.items, [TOYOTA])

    def test_update_reloads_chart_when_finished(self):
        code = ("from kabutrainer.data.store import *; import datetime as dt, sys; "
                "s = PriceStore(sys.argv[1]); "
                "s.write_bars('2914.T', [Bar(dt.date(2026, 1, 5), 1, 1, 1, 1, 1)]); print('済')")
        self.win.start_update(["-c", code, str(self.win.db)])
        self.wait_update()
        self.assertEqual(len(self.win.chart.data), 301)
        self.assertIn("更新が終わりました", self.win.status.text())
        self.assertIn("2026/01/05", self.win.status.text())

    def test_update_can_be_stopped_and_failure_is_shown(self):
        self.win.start_update(["-c", "import time; time.sleep(60)"])
        self.win.process.waitForStarted()
        self.win.stop_update()
        self.wait_update()
        self.assertIn("止めました", self.win.status.text())
        self.win.start_update(["-c", "print('通信エラー'); raise SystemExit(1)"])
        self.wait_update()
        self.assertIn("通信エラー", self.win.status.text())


if __name__ == "__main__":
    unittest.main()
