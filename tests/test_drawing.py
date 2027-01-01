"""図形、ボックスの配置、手法の成績のテスト。"""
from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from test_chart import TestWindow, make_bars

import numpy as np
from PySide6 import QtCore, QtGui, QtTest, QtWidgets

from kabutrainer import analysis as an
from kabutrainer import drawings as dr
from kabutrainer import pattern_stats as ps
from kabutrainer.data.store import PriceStore, Symbol
from kabutrainer.ui.main_window import MainWindow

D = dt.date


class TestShapes(unittest.TestCase):
    def test_distance(self):
        line = dr.Shape(dr.LINE, [(D(2024, 1, 1), 0), (D(2024, 1, 2), 0)])
        self.assertEqual(dr.distance(line, [(0, 0), (10, 0)], 5, 3), 3)
        self.assertEqual(dr.distance(line, [(0, 0), (10, 0)], 13, 4), 5)
        rect = dr.Shape(dr.RECT, line.points)
        self.assertEqual(dr.distance(rect, [(0, 0), (10, 10)], 5, 5), 5)  # 中ではなく枠で選ぶ
        flat = dr.Shape(dr.HLINE, line.points[:1])
        self.assertEqual(dr.distance(flat, [(0, 7)], 999, 9), 2)

    def test_book_round_trip_and_broken_file_is_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "drawings.json"
            shape = dr.Shape(dr.LINE, [(D(2024, 1, 1), 1.5), (D(2024, 2, 1), 2.5)], "#ff0000", 3.0)
            dr.ShapeBook(path).set("7203.T", [shape])
            book = dr.ShapeBook(path)
            self.assertEqual((book.get("7203.T"), book.get("2914.T")), ([shape], []))
            self.assertEqual(book.merge({"7203.T": [shape], "2914.T": [shape]}), 1)
            path.write_text("{壊れた", encoding="utf-8")
            dr.ShapeBook(path).set("7203.T", [])
            self.assertEqual((Path(tmp) / "drawings.broken.json").read_text(encoding="utf-8"), "{壊れた")
        with self.assertRaises(ValueError):
            dr.Shape.from_dict({**shape.to_dict(), "kind": "circle"})


class TestStats(unittest.TestCase):
    def test_tally_counts_direction_and_base(self):
        rng = np.random.default_rng(0)
        samples = []
        for n in range(4000):
            marked = n % 4 == 0
            move = float(rng.normal(-0.02 if marked else 0.0, 0.01))
            samples.append((n % 60, (move, move), ["弱い形|-1"] if marked else ["まれな形|1"] if n % 401 == 1 else []))
        data = ps.tally(samples)
        self.assertNotIn("まれな形|1", data["patterns"])  # 回数が少ない
        stats = ps.PatternStats({**data, "symbols": 1, "latest": "2026-01-01"})
        found = an.Finding(an.FORM, "弱い形", 90, an.DOWN, "", "")
        s = stats.get(found)
        self.assertEqual(s.count, 1000)
        self.assertGreater(s.hit(an.DOWN), 0.95)
        self.assertLess(s.base(an.DOWN), 0.7)
        self.assertIn("当たりやすい", stats.sentence(found))
        found.name = "まれな形"
        self.assertIn("満たない", stats.sentence(found))

    def test_difference_within_error_is_called_so(self):
        s = ps.Stat(1000, 0.52, 0.46, 0.0, 0.50, 0.48, 0.01)
        self.assertIn("誤差", s.verdict(an.UP))

    def test_build_from_database_and_bundled_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Path(tmp) / "p.sqlite3"
            with PriceStore(db) as store:
                store.sync_symbols([Symbol("1.T", "1", "A", "プライム", "stock", 100)], "stock")
                store.write_bars("1.T", make_bars(600))
            data = ps.build(db, workers=1, per_symbol=30)
            self.assertEqual((data["samples"], data["symbols"]), (30, 1))
            ps.save(data, Path(tmp) / ps.FILE_NAME)
            self.assertEqual(ps.PatternStats.load(Path(tmp)).data["samples"], 30)
        with tempfile.TemporaryDirectory() as tmp:
            bundled = ps.PatternStats.load(Path(tmp))
            self.assertIsNotNone(bundled, "付属の集計が分析の版と合っていない。stats を実行し直す")
            self.assertGreater(bundled.data["samples"], 100_000)


class TestDrawingScreen(TestWindow):
    def at(self, i, price):
        """足の番号と価格から、チャートの部品の中の位置を求める。"""
        chart = self.win.chart
        scene = chart.price.getViewBox().mapViewToScene(QtCore.QPointF(i, price))
        return chart.panes[0].widget.mapFromScene(scene)

    def drag(self, start, end):
        view = self.win.chart.panes[0].widget.viewport()
        left, none = QtCore.Qt.MouseButton.LeftButton, QtCore.Qt.KeyboardModifier.NoModifier
        a, b = self.at(*start), self.at(*end)
        QtTest.QTest.mousePress(view, left, none, a)
        for t in (0.3, 0.6, 1.0):
            p = QtCore.QPointF(a) + (QtCore.QPointF(b) - QtCore.QPointF(a)) * t
            QtWidgets.QApplication.sendEvent(view, QtGui.QMouseEvent(
                QtCore.QEvent.Type.MouseMove, p, view.mapToGlobal(p), none and left or QtCore.Qt.MouseButton.NoButton,
                left, none))
            QtTest.QTest.qWait(15)
        QtTest.QTest.mouseRelease(view, left, none, b)
        self.app.processEvents()

    def click(self, i, price):
        QtTest.QTest.mouseClick(self.win.chart.panes[0].widget.viewport(),
                                QtCore.Qt.MouseButton.LeftButton, pos=self.at(i, price))
        self.app.processEvents()

    def test_draw_select_move_delete_with_mouse(self):
        self.pick("2914")
        win, chart = self.win, self.win.chart
        dates = chart.data.dates
        win.ribbon.buttons["直線"].click()
        self.assertTrue(win.tool_buttons[dr.LINE].isChecked())
        self.drag((220, 100), (260, 105))
        self.assertEqual(len(chart.shapes), 1)
        line = chart.shapes[0]
        self.assertEqual([d for d, _ in line.points], [dates[220], dates[260]])
        self.assertAlmostEqual(line.points[1][1], 105, delta=0.2)
        self.assertEqual(chart.tool, "")
        self.assertIsNone(chart.selection)  # 図形を描いても期間は選ばれない

        self.click(200, 99)   # 何もない所
        self.assertIsNone(chart.selected)
        self.click(240, 102.5)
        self.assertIs(chart.selected, line)
        win.set_shape_color("#00aa00")
        win.set_shape_width(5.0)
        self.assertEqual((line.color, line.width), ("#00aa00", 5.0))
        self.drag((240, 102.5), (230, 101.5))  # 全体を動かす
        self.assertEqual([d for d, _ in line.points], [dates[210], dates[250]])
        self.drag((250, line.points[1][1]), (270, 100))  # 端だけを動かす
        self.assertEqual([d for d, _ in line.points], [dates[210], dates[270]])
        saved = dr.ShapeBook(win.db.parent / "drawings.json").get("2914.T")
        self.assertEqual(saved, [line])

        self.drag((200, 99), (215, 99))  # 図形のない所のドラッグは期間の選択のまま
        self.assertEqual(chart.selection, (200, 215))

        self.click(*[(210 + 270) // 2, sum(p for _, p in line.points) / 2])
        chart.setFocus()
        QtTest.QTest.keyClick(chart, QtCore.Qt.Key.Key_Backspace)
        self.assertEqual(chart.shapes, [])

    def test_shapes_follow_the_symbol_and_clear_only_that_one(self):
        self.pick("2914")
        win, chart = self.win, self.win.chart
        chart.set_tool(dr.HLINE)
        self.click(250, 103)
        chart.set_tool(dr.RECT)
        self.drag((230, 100), (245, 104))
        self.assertEqual([s.kind for s in chart.shapes], [dr.HLINE, dr.RECT])
        self.pick("7203")
        self.assertEqual(chart.shapes, [])
        chart.set_tool(dr.HLINE)
        self.click(1, 101)
        self.pick("2914")
        self.assertEqual(len(chart.shapes), 2)
        win.practice._confirm = lambda text: False
        win.ask_clear_shapes()
        self.assertEqual(len(chart.shapes), 2)
        win.practice._confirm = lambda text: True
        win.ask_clear_shapes()
        self.assertEqual((chart.shapes, len(win.shape_book.get("7203.T"))), ([], 1))

    def test_shapes_after_the_practice_day_stay_hidden(self):
        self.pick("2914")
        win, chart = self.win, self.win.chart
        dates = list(chart.data.dates)
        chart.shapes = [dr.Shape(dr.HLINE, [(dates[280], 103.0)]),
                        dr.Shape(dr.LINE, [(dates[100], 100.0), (dates[150], 104.0)])]
        chart.shapes_changed.emit()
        win.practice.start(dates[200], 1_000_000)
        self.assertEqual([s.kind for s in chart.shown_shapes], [dr.LINE])
        self.assertIn("1個は隠しています", win.status.text())
        chart.set_tool(dr.HLINE)   # 練習中に描いても、隠れている図形は消えない
        self.click(190, 102)
        self.assertEqual(len(win.shape_book.get("2914.T")), 3)

    def test_click_leaves_a_vertical_line(self):
        self.pick("2914")
        win, chart = self.win, self.win.chart
        dates = list(chart.data.dates)
        self.click(250, 103)
        self.assertEqual(chart.pinned, dates[250])
        for pane in chart.panes:
            self.assertTrue(pane.pin.isVisible())
            self.assertEqual(pane.pin.value(), 250)
        chart._mouse_moved(chart.panes[0], QtCore.QPointF(-50, -50))  # カーソルが外へ出ても残る
        self.assertTrue(chart.panes[0].pin.isVisible())
        self.assertIn(f"{dates[250]:%Y/%m/%d}", chart.info.text())
        self.click(240, 103)
        self.assertEqual(chart.panes[0].pin.value(), 240)
        win.add_indicator("rsi")                     # 描き直しても残る
        self.assertEqual([p.pin.value() for p in chart.panes], [240] * 3)
        win.practice.start(dates[200], 1_000_000)    # 練習日より先の線は出さない
        self.assertFalse(chart.panes[0].pin.isVisible())
        self.click(190, 103)
        win.practice.next_day()
        self.assertEqual(chart.pinned_index, 190)
        self.click(190, 103)
        self.assertIsNone(chart.pinned)

    def test_drawing_box_follows_the_tab(self):
        self.pick("2914")
        win, chart, box = self.win, self.win.chart, self.win.draw_box
        self.assertFalse(box.isVisible())
        win.ribbon.setCurrentIndex(2)
        self.assertTrue(box.isVisible())
        box.tools[dr.LINE].click()
        self.assertEqual(chart.tool, dr.LINE)
        self.assertTrue(box.tools[dr.LINE].isChecked() and win.tool_buttons[dr.LINE].isChecked())
        self.drag((220, 100), (260, 105))
        self.assertEqual(len(chart.shapes), 1)
        self.assertTrue(box.isVisible())             # 描いた後も続けて選べる
        box.delete.click()
        self.assertEqual(chart.shapes, [])

        left, start = QtCore.Qt.MouseButton.LeftButton, box.pos()
        QtTest.QTest.mousePress(box, left, pos=QtCore.QPoint(20, 12))
        QtTest.QTest.mouseMove(box, QtCore.QPoint(60, 42))
        self.app.processEvents()
        QtTest.QTest.mouseRelease(box, left, pos=QtCore.QPoint(20, 12))
        self.assertNotEqual(box.pos(), start)
        self.assertEqual(win.settings.value("draw_box"), box.pos())

        box.tools[dr.RECT].click()
        box.finish.click()
        self.assertFalse(box.isVisible())
        self.assertEqual((chart.tool, win.ribbon.currentIndex()), ("", 3))

    def test_boxes_move_and_layout_is_kept(self):
        win = self.win
        area = QtCore.Qt.DockWidgetArea
        closable = QtWidgets.QDockWidget.DockWidgetFeature.DockWidgetClosable
        self.assertFalse(win.info_dock.features() & closable)
        win.info_dock.close()
        self.assertTrue(win.info_dock.isVisible())
        win.addDockWidget(area.LeftDockWidgetArea, win.ribbon_dock)
        win.addDockWidget(area.BottomDockWidgetArea, win.info_dock)
        win.tabifyDockWidget(win.dock, win.practice_dock)
        self.app.processEvents()
        win.close()
        again = MainWindow(win.db)
        try:
            again.show()
            self.app.processEvents()
            self.assertEqual(again.dockWidgetArea(again.ribbon_dock), area.LeftDockWidgetArea)
            self.assertEqual(again.dockWidgetArea(again.info_dock), area.BottomDockWidgetArea)
            self.assertEqual(again.tabifiedDockWidgets(again.dock), [again.practice_dock])
            again.reset_layout()
            self.app.processEvents()
            self.assertEqual(again.dockWidgetArea(again.ribbon_dock), area.TopDockWidgetArea)
            self.assertEqual(again.dockWidgetArea(again.info_dock), area.TopDockWidgetArea)
            self.assertLess(again.info_dock.y(), again.ribbon_dock.y())
            self.assertFalse(again.tabifiedDockWidgets(again.dock))
        finally:
            again.close()

    def test_ribbon_wraps_when_narrow(self):
        page = self.win.ribbon.widget(4)
        self.assertGreater(page.flow.heightForWidth(200), 3 * page.flow.heightForWidth(2000))

    def test_export_all_carries_shapes_and_settings(self):
        self.pick("2914")
        win, chart = self.win, self.win.chart
        chart.set_tool(dr.HLINE)
        self.click(250, 103)
        win.add_indicator("rsi")
        path = win.db.parent / "all.json"
        practice = win.practice
        practice._save_path = lambda *a: path
        practice.export_all()
        self.assertEqual(len(json.loads(path.read_text(encoding="utf-8"))["drawings"]["symbols"]["2914.T"]), 1)
        chart.clear_shapes()
        win.set_indicators([])
        practice.import_records(path, lambda s: False)
        practice._confirm = lambda text: True
        self.assertTrue(practice.import_settings(path))
        self.assertEqual(len(win.shape_book.get("2914.T")), 1)
        self.assertIn("rsi", [i.key for i in chart.indicators])

    def test_analysis_shows_past_record(self):
        self.pick("2914")
        self.win.chart.select_range(200, 280)
        self.win.analyze_selection()
        text = self.win.analysis.text()
        self.assertIn("過去の成績", text)
        self.assertIn("上場廃止の銘柄は含まず", text)


# 画面の土台だけを借りる。チャートのテストを二重に走らせない
for _name in [n for n in dir(TestWindow) if n.startswith("test_")]:
    if _name not in TestDrawingScreen.__dict__:
        setattr(TestDrawingScreen, _name, None)
del TestWindow


if __name__ == "__main__":
    unittest.main()
