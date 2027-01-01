"""ドラッグで期間を選ぶ、右クリックメニュー、大きな操作ボタン、1日戻る、建玉を選んで売る。"""
from __future__ import annotations

import json
import unittest

from test_practice import TestPracticeScreen, bars, session  # QT_QPA_PLATFORM もここで決まる

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtTest import QTest

from kabutrainer import practice as pr
from kabutrainer.ui.sell_dialog import SellDialog

LEFT = QtCore.Qt.MouseButton.LeftButton
RIGHT = QtCore.Qt.MouseButton.RightButton
NONE = QtCore.Qt.KeyboardModifier.NoModifier


class TestLots(unittest.TestCase):
    def two_lots(self):
        s, b, costs = session(), bars([100, 100, 200, 300, 300, 300]), pr.Costs()
        s.advance(b, 200, "", costs)  # 100円で200株
        s.advance(b, 100, "", costs)  # 200円で100株
        return s, b, costs

    def test_chosen_lot_decides_the_profit(self):
        s, b, costs = self.two_lots()
        newer = s.account(costs).lots[1][0]
        s.advance(b, -100, "", costs, lots=[[newer, 100]])
        a = s.account(costs)
        self.assertEqual((a.qty, a.avg, a.realized), (200, 100, 10_000))
        self.assertEqual(a.cash, 1_000_000 - 20_000 - 20_000 + 30_000)
        self.assertEqual(pr.Session.from_dict(json.loads(json.dumps(s.to_dict()))), s)
        self.assertIn(f"決済した建玉: {newer}分 100", pr.export_text(s, b, costs))

    def test_bad_lot_choice_is_refused(self):
        s, b, costs = self.two_lots()
        old, new = (lot[0] for lot in s.account(costs).lots)
        for lots, order in (([[new, 200]], -200), ([[old, 50], [new, 50]], -100),
                            ([["2000-01-01", 100]], -100), ([[old, 100]], -200), ([[old, 100]], 100)):
            with self.assertRaises(ValueError):
                s.advance(b, order, "", costs, lots=lots)
        self.assertEqual(len(s.days), 2)

    def test_back_one_day_undoes_the_trade(self):
        s, b, costs = self.two_lots()
        s.deposit(5000)
        s.back()
        a = s.account(costs)
        self.assertEqual((a.qty, a.cash, s.undone), (200, 1_005_000 - 20_000, 1))
        s.back()
        with self.assertRaises(ValueError):
            s.back()
        self.assertEqual(s.account(costs).cash, 1_005_000)


class TestOperations(TestPracticeScreen):
    def point(self, index):
        """index 番目の足の中ほどの、画面の部品と座標。"""
        pane = self.win.chart.panes[0]
        y = sum(pane.plot.viewRange()[1]) / 2
        scene = pane.plot.getViewBox().mapViewToScene(QtCore.QPointF(index, y))
        return pane.widget.viewport(), pane.widget.mapFromScene(scene)

    def drag(self, start, end):
        target, a = self.point(start)
        _, b = self.point(end)
        QTest.mousePress(target, LEFT, NONE, a)
        for point in (QtCore.QPoint((a.x() + b.x()) // 2, a.y()), b):
            QtWidgets.QApplication.sendEvent(target, QtGui.QMouseEvent(
                QtCore.QEvent.Type.MouseMove, QtCore.QPointF(point),
                QtCore.QPointF(target.mapToGlobal(point)), QtCore.Qt.MouseButton.NoButton, LEFT, NONE))
            QTest.qWait(30)
        QTest.mouseRelease(target, LEFT, NONE, b)
        self.app.processEvents()

    def test_left_drag_selects_candles_without_moving_the_chart(self):
        self.pick("7203")
        chart = self.win.chart
        before = chart.price.viewRange()[0]
        self.drag(150, 131)
        self.assertEqual(chart.price.viewRange()[0], before)
        self.assertEqual(chart.selection, (131, 150))
        self.assertTrue(chart.selection_text.startswith("20本（"))
        self.assertTrue(chart.panes[1].region.isVisible())
        self.win.set_selection_color("#336699")
        self.assertEqual(chart.panes[0].region.brush.color().name(), "#336699")
        chart.clear_selection()
        self.assertFalse(chart.selection_label.isVisible())

    def test_right_click_starts_practice_from_that_candle(self):
        self.pick("7203")
        chart, practice = self.win.chart, self.win.practice
        asked = []
        chart.menu_asked.disconnect()
        chart.menu_asked.connect(lambda i, pos: asked.append(i))
        QTest.mouseClick(*self.point(140)[:1], RIGHT, NONE, self.point(140)[1])
        self.assertEqual(asked, [140])
        practice._ask_amount = lambda title, initial: 500_000
        menu = self.win.chart_menu(140)
        texts = [a.text() for a in menu.actions() if a.text()]
        date = chart.data.dates[140]
        self.assertEqual(texts[0][:5], f"{date.year}年")
        self.assertEqual(texts[1:], ["ここを練習開始日とする", "架空資金の入金…", "取引終了"])
        self.assertFalse(menu.actions()[-1].isEnabled())
        self.assertFalse(self.win.action_box.isVisible())
        practice.ask_funds()  # 始める前に資金を決める
        practice._ask_amount = lambda title, initial: self.fail("資金を聞き直さない")
        menu.actions()[2].trigger()
        self.assertEqual(practice.session.start, date.isoformat())
        self.assertEqual(practice.session.deposits[0][1], 500_000)
        self.assertEqual(len(chart.data), 141)
        self.assertTrue(self.win.action_box.isVisible())

    def test_action_box_buttons_and_selling_a_lot(self):
        self.start()
        practice, box = self.win.practice, self.win.action_box
        buttons = box.buttons
        buttons["buy"].click()
        buttons["next"].click()
        buttons["buy"].click()
        buttons["next"].click()
        lots = practice.session.account(practice.costs).lots
        self.assertEqual(len(lots), 2)
        dialog = SellDialog(lots, 100, 300.0)
        self.assertFalse(dialog.ok.isEnabled())
        dialog.boxes[1].setValue(100)
        self.assertEqual(dialog.picks(), [[lots[1][0], 100]])
        practice.sell_lots(dialog.picks())
        self.assertIn("分 100", box.order.text())
        buttons["next"].click()
        self.assertEqual([l[0] for l in practice.session.account(practice.costs).lots], [lots[0][0]])
        days = len(self.win.chart.data)
        buttons["back"].click()
        self.assertEqual(len(self.win.chart.data), days - 1)
        self.assertEqual(len(practice.session.account(practice.costs).lots), 2)
        practice.end()
        self.assertFalse(box.isVisible())


# 画面の土台だけを借りる。練習側のテストを二重に走らせない
for _name in [n for n in dir(TestPracticeScreen) if n.startswith("test_")]:
    if _name not in TestOperations.__dict__:
        setattr(TestOperations, _name, None)
del TestPracticeScreen


if __name__ == "__main__":
    unittest.main()
