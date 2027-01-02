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
import pyqtgraph as pg
from PySide6 import QtCore, QtGui, QtWidgets

from kabutrainer import chart_data as cd
from kabutrainer import indicators as ind
from kabutrainer.data.store import Bar, PriceStore, Symbol
from kabutrainer.ui.indicator_dialog import IndicatorDialog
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
        self.assertEqual([t for _, t in years], ["2025/1", "2026/1", "2027/1"])

    def test_period_bars(self):
        dates = [b.date for b in make_bars(600)]
        self.assertEqual(cd.period_bars(dates, "1日"), 1)
        self.assertEqual(cd.period_bars(dates, "5日"), 5)
        self.assertEqual(cd.period_bars(dates, "すべて"), 600)
        self.assertIn(cd.period_bars(dates, "1ヶ月"), range(20, 24))
        self.assertIn(cd.period_bars(dates, "1年"), range(259, 263))
        self.assertEqual(cd.period_bars(dates, "年初来"),
                         sum(d.year == dates[-1].year for d in dates))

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
        self.win.documents.ask = lambda message, closing: ("discard", None)  # 確認の画面で止まらないようにする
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
        self.assertAlmostEqual(x1 - x0, 132, delta=1)  # 120本と、予想レンジを描く右の余白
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
        self.assertTrue(self.win.chart.panes[-1].plot.getAxis("bottom").isVisible())

    def test_y_axis_follows_visible_range(self):
        with PriceStore(self.win.db) as s:
            s.write_bars("2914.T", [Bar(D(2024, 1, 1), 5000, 5000, 5000, 5000, 1)])
        self.win.reload()
        chart = self.win.chart
        self.assertLess(chart.price.viewRange()[1][1], 200)
        chart.price.setXRange(0, 50, padding=0)
        self.assertGreater(chart.price.viewRange()[1][1], 5000)

    def test_wheel_zooms_and_sideways_swipe_pans(self):
        vp = self.win.chart.panes[0].widget.viewport()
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

    def test_every_indicator_can_be_shown_and_is_saved(self):
        for key in ind.SPECS:
            self.win.add_indicator(key)
        self.win.grab()
        chart = self.win.chart
        self.assertEqual(len(chart.panes), 6)  # 本体 + 出来高2 + RSI, MACD, ストキャス
        x = chart.price.viewRange()[0]
        for pane in chart.panes[1:]:
            np.testing.assert_allclose(pane.plot.viewRange()[0], x)
        saved = [i.to_dict() for i in chart.indicators]
        self.assertEqual([i.to_dict() for i in self.win._load_indicators()], saved)
        self.pick("usd")
        self.assertFalse(chart.has_volume)
        self.win.set_indicators(ind.defaults())
        self.assertEqual(len(chart.panes), 1)

    def test_indicator_buttons_show_and_hide(self):
        buttons, chart = self.win.indicator_buttons, self.win.chart
        self.assertEqual([k for k, b in buttons.items() if b.isChecked()], ["zigzag", "volume"])
        for key in ("ichimoku", "macd", "rsi"):
            buttons[key].click()
            self.assertTrue(buttons[key].isChecked())
        self.assertEqual([p.indicator.key for p in chart.panes[1:]], ["volume", "macd", "rsi"])
        chart.indicators[-1].params["period"] = 9
        buttons["rsi"].click()
        self.assertFalse(buttons["rsi"].isChecked())
        self.assertNotIn("rsi", [i.key for i in chart.indicators])
        buttons["rsi"].click()  # 消す前の設定で戻る
        self.assertEqual(chart.indicators[-1].title, "RSI（9）")
        self.win.set_indicators(ind.defaults())
        self.assertFalse(buttons["macd"].isChecked())

    def test_zigzag_marks_turns_and_open_leg(self):
        chart = self.win.chart
        self.assertIn("zigzag", [i.key for i in chart.indicators])
        rng = np.random.default_rng(5)
        c = 1000 * np.exp(np.cumsum(rng.normal(0, 0.03, 300)))
        dates = [D(2024, 1, 1) + dt.timedelta(days=n) for n in range(300)]
        chart.set_data(cd.ChartData(dates, c, c * 1.01, c * 0.99, c, np.ones(300)))
        texts = [x.textItem.toPlainText() for x in chart.panes[0].plot.items if isinstance(x, pg.TextItem)]
        self.assertTrue(any(t.startswith("山 ") for t in texts) and any(t.startswith("谷 ") for t in texts))
        self.assertEqual(sum("未確定" in t for t in texts), 1)
        self.assertIn("ジグザグ", chart.info.text())

    def test_every_indicator_is_in_one_group(self):
        keys = [k for _, _, group in ind.GROUPS for k in group]
        self.assertEqual(sorted(keys), sorted(ind.SPECS))
        self.assertEqual(sorted([*self.win.indicator_buttons, *ind.AVERAGES]), sorted(keys))

    def test_heading_wraps_with_its_buttons(self):
        page = self.win.indicator_buttons["rsi"].parentWidget()
        labels = page.findChildren(QtWidgets.QLabel)
        self.assertEqual([l.text() for l in labels], ["トレンド系", "オシレーター系", "出来高系", "設定"])
        items = [page.flow.itemAt(i).widget() for i in range(page.flow.count())]
        for width in range(300, 1400, 50):
            page.flow.setGeometry(QtCore.QRect(0, 0, width, 400))
            for label in labels:
                button = items[items.index(label) + 1]
                self.assertAlmostEqual(label.geometry().center().y(), button.geometry().center().y(), delta=3)
                self.assertLessEqual(button.geometry().right(), width)

    def test_numbers_carry_the_names_of_their_lines(self):
        for key in ("ichimoku", "macd", "rsi"):
            self.win.add_indicator(key)
        chart = self.win.chart
        chart._show_info(len(chart.data) - 1)
        text = chart.info.text()
        for name in ("一目均衡表（9・26・52）", "転換線 ", "基準線 ", "先行スパンA ", "先行スパンB "):
            self.assertIn(name, text)
        self.assertNotIn("遅行スパン", text)  # 最新の足にはまだ値がない
        lines = text.count("<br>")
        chart._show_info(100)
        self.assertIn("遅行スパン ", chart.info.text())
        chart._show_info(0)  # 値がまだなくても、行数は同じ
        self.assertEqual(chart.info.text().count("<br>"), lines)
        chart._show_info(len(chart.data) - 1)
        macd, rsi = (p.label.toPlainText() for p in chart.panes[2:])
        self.assertIn("シグナル", macd)
        self.assertTrue(rsi.startswith("RSI（14）"), rsi)

    def test_dialog_can_add_the_same_band_twice(self):
        dialog = IndicatorDialog(self.win.chart.indicators)
        dialog.add_other("bb")
        dialog.add_other("bb")
        self.assertEqual([i.key for i in dialog.items[-2:]], ["bb", "bb"])
        self.assertEqual(dialog.list.currentRow(), len(dialog.items) - 1)

    def test_hint_shows_the_definition_under_the_name(self):
        from kabutrainer.analysis import definition, definition_html
        chart, name = self.win.chart, "グランビルの法則 売り①"
        last = len(chart.data) - 1
        chart.show_hint([(last - 5, 100), (last, 101)], [], name, definition_html(name))
        label = chart.hints[-1]
        self.assertEqual(label.textItem.toPlainText(), f"{name}\n{definition(name)}")
        self.assertIn("#d00000", label.toHtml())
        self.win.grab()
        box = chart.price.getViewBox().sceneBoundingRect()
        shown = label.mapRectToScene(label.boundingRect())
        self.assertTrue(box.left() - 1 <= shown.left() and shown.right() <= box.right() + 1)   # 端でも切れない
        chart.clear_hint()

    def test_period_buttons_keep_panes_aligned(self):
        self.win.add_indicator("rsi")
        for name, button in self.win.period_buttons.items():
            button.click()
            x0, x1 = self.win.chart.price.viewRange()[0]
            self.assertGreater(x1, 298, name)
            np.testing.assert_allclose(self.win.chart.panes[-1].plot.viewRange()[0], (x0, x1))
        self.win.period_buttons["5日"].click()
        x0, x1 = self.win.chart.price.viewRange()[0]
        self.assertAlmostEqual(x1 - x0, 5, delta=0.01)

    def test_manual_y_zoom_stays_until_fit(self):
        chart = self.win.chart
        before = chart.price.viewRange()[1]
        chart.zoom_y(3.0)
        chart.price.setXRange(0, 60, padding=0)
        y0, y1 = chart.price.viewRange()[1]
        self.assertAlmostEqual(y1 - y0, 3 * (before[1] - before[0]))
        chart.fit()
        y0, y1 = chart.price.viewRange()[1]
        self.assertLess(y1 - y0, 2 * (before[1] - before[0]))

    def test_list_shows_quotes(self):
        row = self.win.model.items.index(TOYOTA)
        text = [self.win.model.index(row, c).data() for c in range(5)]
        self.assertEqual(text, ["7203", "トヨタ自動車", "102.0", "+1.0", "+0.99%"])

    def test_indicator_dialog_changes_only_on_ok(self):
        dialog = IndicatorDialog(self.win.chart.indicators)
        dialog.remove_current()
        self.assertEqual(len(dialog.items), len(self.win.chart.indicators) - 1)

    def test_dialog_adds_and_removes_moving_averages(self):
        dialog = IndicatorDialog(self.win.chart.indicators)
        dialog.add_average("ema")
        new = dialog.items[dialog.list.currentRow()]
        self.assertEqual((dialog.list.currentRow(), new.key, new.title), (3, "ema", "指数平均 10"))
        self.assertEqual(dialog.remove.text(), "この移動平均線を削除")
        for _ in range(9):
            dialog.add_average("sma")
        lines = ind.averages(dialog.items)
        self.assertEqual(len(lines), 10)
        self.assertEqual(len({i.colors[0] for i in lines}), 10)
        self.assertEqual(len({i.params["period"] for i in lines}), 10)
        self.assertFalse(dialog.add.isEnabled())
        dialog.list.setCurrentRow(3)
        dialog.remove_current()
        self.assertTrue(dialog.add.isEnabled())
        self.assertNotIn(new, dialog.items)
        self.assertEqual(len(ind.averages(self.win.chart.indicators)), 3)  # OK までは変えない
        while dialog.items:
            dialog.remove_current()
        self.assertFalse(dialog.remove.isEnabled())
        dialog.add_average("sma")
        self.win.set_indicators(dialog.items)
        self.assertEqual([i.title for i in self.win.chart.indicators], ["移動平均 5"])

    def test_stale_symbol_only_is_refreshed(self):
        self.assertTrue(self.win.needs_refresh(JT))
        with PriceStore(self.win.db) as s:
            s.write_bars("2914.T", [Bar(D(2099, 1, 5), 1, 1, 1, 1, 1)])
        self.assertFalse(self.win.needs_refresh(JT))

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

    def test_time_bar_moves_the_period(self):
        bar, price = self.win.time_bar, self.win.chart.price
        self.assertTrue(bar.isEnabled())
        self.assertEqual(bar.value(), bar.maximum())  # 初めは最新の足が見えている
        x0, x1 = price.viewRange()[0]
        bar.setValue(0)
        a, b = price.viewRange()[0]
        self.assertAlmostEqual(a, self.win.chart.time_limits()[0], places=3)
        self.assertAlmostEqual(b - a, x1 - x0, places=3)  # 幅は変えない
        for pane in self.win.chart.panes:
            self.assertAlmostEqual(pane.plot.viewRange()[0][0], a, places=3)
        bar.triggerAction(bar.SliderAction.SliderPageStepAdd)
        self.assertAlmostEqual(price.viewRange()[0][0], b, delta=0.1)
        bar.setValue(bar.maximum())
        self.assertAlmostEqual(price.viewRange()[0][1], x1, delta=0.1)

    def test_time_bar_follows_the_chart(self):
        bar, chart = self.win.time_bar, self.win.chart
        page = bar.pageStep()
        chart.zoom_x(0.5)
        self.assertAlmostEqual(bar.pageStep(), page / 2, delta=1)
        chart.price.setXRange(50, 100, padding=0)
        self.assertAlmostEqual(bar.value() / bar.singleStep(), 50 - chart.time_limits()[0], delta=0.1)
        self.assertAlmostEqual(chart.price.viewRange()[0][0], 50, places=3)  # 合わせるだけで、動かさない
        chart.show_period("すべて")
        self.pick("9999")
        self.assertFalse(bar.isEnabled())
        self.pick("2914")
        self.assertTrue(bar.isEnabled())
        self.assertEqual(bar.value(), bar.maximum())

    def test_time_bar_leaves_the_keyboard_to_practice(self):
        self.assertEqual(self.win.time_bar.focusPolicy(), QtCore.Qt.FocusPolicy.NoFocus)
        self.assertFalse(self.win.chart.isAncestorOf(self.win.time_bar))  # 撮影した画像に写らない


if __name__ == "__main__":
    unittest.main()
