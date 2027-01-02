"""建玉の見える化と助言のテスト。"""
from __future__ import annotations

import unittest

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtTest import QTest

from test_practice import TestPracticeScreen, bars, session

from kabutrainer import position as ps
from kabutrainer import practice as pr

COSTS = pr.Costs(short_fee=0)  # 貸株料を入れない、手法の段階だけの計算


class TestPosition(unittest.TestCase):
    def test_every_step_of_the_method(self):
        """3000円で買い、2900円で売り建て、2700円で買い戻して買い増し、2800円で利益。"""
        b = bars([3000, 3000, 2900, 2850, 2700, 2700, 2800, 2800])
        s = session(cash=3_000_000)
        see = lambda price: ps.read(s, price, 1.0, COSTS)
        self.assertEqual((see(3000).step, see(3000).break_even), (0, None))
        s.advance(b, 100, "", COSTS)
        v = see(2900)
        self.assertEqual((v.step, v.net, v.profit, v.break_even), (1, 100, -10_000, 3000))
        self.assertIn("約10,000円で止まります", v.advice[1])
        s.advance(b, -100, "", COSTS, mode="open")          # 2900円で同じ数を売る
        for price in (2500, 2900, 3500):                    # 株価がどこでも損益は同じ
            v = see(price)
            self.assertEqual((v.step, v.net, v.profit, v.break_even), (2, 0, -10_000, None))
        s.advance(b, -100, "", COSTS, mode="open")          # 2850円で売りを主にする
        v = see(2850)
        self.assertEqual((v.step, v.net, v.short, v.short_avg, v.profit), (3, -100, 200, 2875, -10_000))
        self.assertEqual(v.break_even, 2750)
        s.advance(b, 200, "", COSTS, mode="close")          # 2700円で買い戻す
        v = see(2700)
        self.assertEqual((v.step, v.realized, v.profit, v.break_even), (6, 35_000, 5_000, 2650))
        v = see(2600)
        self.assertEqual((v.step, v.profit), (4, -5_000))
        self.assertIn("2,650.0 から 2,625.0", v.advice[2])
        s.advance(b, 100, "", COSTS)                        # 2700円で買い増す
        v = see(2650)
        self.assertEqual((v.step, v.net, v.profit, v.break_even), (5, 200, -5_000, 2675))
        self.assertEqual((see(2800).step, see(2800).profit), (6, 25_000))
        s.advance(b, -200, "", COSTS, mode="close")
        self.assertEqual((see(1).step, see(1).profit), (0, 25_000))
        s.advance(b, 100, "", COSTS)                        # 次に建てたら、1段階目から
        self.assertEqual(see(2700).step, 1)

    def test_break_even_gives_zero_profit_with_costs_and_fx(self):
        costs = pr.Costs(tiers=pr.FEE_PRESETS["楽天証券 超割コース（現物・参考値）"], tax=True)
        s = session(cash=3_000_000)
        b = bars([1000, 1000, 900, 800, 800])
        for order, mode in ((200, ""), (-100, "open"), (100, "close")):
            s.advance(b, order, "", costs, mode=mode)
        v = ps.read(s, 800, 1.0, costs)
        self.assertAlmostEqual(s.profit(v.break_even, 1.0, costs), 0)
        fx = session("fx", cash=500_000)
        fx.advance(bars([1.1, 1.1, 1.2]), -1000, "", pr.Costs(spreads={}), lambda d, o: 150.0)
        v = ps.read(fx, 1.2, 150.0, COSTS)
        self.assertAlmostEqual(v.break_even, 1.1)
        self.assertAlmostEqual(v.profit, -15_000)

    def test_preview_changes_nothing(self):
        s = session(cash=3_000_000)
        s.advance(bars([1000, 1000, 900]), 100, "", COSTS)
        before = s.to_dict()
        after = ps.preview(s, 100, "open", None, 900, 1.0, COSTS)
        self.assertEqual((after.long, after.break_even), (200, 950))
        self.assertEqual(s.to_dict(), before)


class TestPositionScreen(TestPracticeScreen):
    def test_panel_and_line(self):
        win, practice = self.win, self.win.practice
        win.search.setText("7203")
        win.search.returnPressed.emit()
        text = practice.panel.position.text
        self.assertIn("練習を始めると", text())
        practice.start(win.chart.data.dates[100], 1_000_000)
        practice.set_order(1, 100, "open")
        self.assertIn("この注文が今日の終値で約定すると", text())
        practice.next_day()
        level = practice.break_even(win.current)
        self.assertAlmostEqual(win.chart.level_line.value(), level)
        self.assertEqual(level, practice.session.account(practice.costs).lots[0][2])
        self.assertNotIn("この注文が", text())
        self.assertEqual(len([i for i in win.chart.price.items if i is win.chart.level_line]), 1)
        other = next(x for x in win.symbols if x.symbol != practice.session.symbol)
        win._show(other)                                     # ほかの銘柄には線を出さない
        self.assertIsNone(win.chart.level_line)
        win._show(practice.symbol())
        self.assertIsNotNone(win.chart.level_line)
        practice.set_order(-1, 100, "open")
        practice.next_day()
        self.assertIsNone(win.chart.level_line)              # 同じ数なら、ゼロになる株価はない
        self.assertIn("損益が固定されています", text())
        practice.end()
        self.assertIn("この練習は終わっています", text())

    def test_level_label_moves_sideways_only(self):
        win, practice, chart = self.win, self.win.practice, self.win.chart
        win.resize(1300, 800)
        win.show()
        win.search.setText("7203")
        win.search.returnPressed.emit()
        practice.start(chart.data.dates[100], 1_000_000)
        practice.set_order(1, 100, "open")
        practice.next_day()
        win.action_box.hide()
        self.app.processEvents()

        def rect():
            return chart.level_line.label.sceneBoundingRect()

        def drag(dx, dy):
            view = chart.price.getViewWidget()           # 日を進めると作り直される
            a = view.mapFromScene(rect().center())
            target, LEFT = view.viewport(), QtCore.Qt.MouseButton.LeftButton
            QTest.mousePress(target, LEFT, pos=a)
            for k in (0.5, 1):
                p = a + QtCore.QPoint(int(dx * k), int(dy * k))
                QtWidgets.QApplication.sendEvent(target, QtGui.QMouseEvent(
                    QtCore.QEvent.Type.MouseMove, QtCore.QPointF(p), QtCore.QPointF(target.mapToGlobal(p)),
                    QtCore.Qt.MouseButton.NoButton, LEFT, QtCore.Qt.KeyboardModifier.NoModifier))
                QTest.qWait(30)
            QTest.mouseRelease(target, LEFT, pos=a + QtCore.QPoint(dx, dy))
            self.app.processEvents()

        before, level, span = rect(), chart.level, chart.price.viewRange()
        drag(-200, 60)
        after = rect()
        self.assertAlmostEqual(after.x(), before.x() - 200, delta=3)     # マウスと同じだけ左へ
        self.assertAlmostEqual(after.y(), before.y(), delta=1)           # 縦には動かない
        self.assertEqual((chart.level_line.value(), chart.price.viewRange()), (level, span))
        self.assertIsNone(chart.selection)                               # 範囲の選択にはならない
        kept = chart.level_pos
        self.assertAlmostEqual(float(win.settings.value("level_pos")), kept)
        practice.next_day()                                              # 進めても同じ位置
        self.assertEqual(chart.level_line.label.orthoPos, kept)
        drag(-3000, 0)
        box = chart.price.getViewBox().sceneBoundingRect()
        self.assertEqual(chart.level_pos, 0)
        self.assertGreaterEqual(rect().left(), box.left() - 2)           # 端でも切れない
        saved = win.settings_dict()
        win.reset_layout()
        self.assertEqual(chart.level_line.label.orthoPos, 0.98)
        win.apply_settings(saved)
        self.assertEqual(chart.level_line.label.orthoPos, 0)
        chart.set_level_pos(0.5)
        chart.set_tool("line")                                           # 描画中は、図形を描くほうを優先
        drag(-100, 30)
        self.assertEqual(chart.level_pos, 0.5)


for _name in [n for n in dir(TestPracticeScreen) if n.startswith("test_")]:
    setattr(TestPositionScreen, _name, None)
del TestPracticeScreen


if __name__ == "__main__":
    unittest.main()
