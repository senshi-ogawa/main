"""ドラッグで期間を選ぶ、右クリックメニュー、大きな操作ボタン、1日戻る、建玉を選んで売る。"""
from __future__ import annotations

import json
import unittest

from test_practice import TestPracticeScreen, bars, session  # QT_QPA_PLATFORM もここで決まる

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtTest import QTest

from kabutrainer import practice as pr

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


class TestShort(unittest.TestCase):
    def test_short_stock_profit_cash_and_both_sides(self):
        s, b, costs = session(cash=50_000), bars([100, 100, 120, 80, 80, 80]), pr.Costs(margin_min=0)
        s.advance(b, -100, "", costs, mode="open")  # 100円で空売り
        self.assertEqual(s.days[-1].action, "信用売り")  # 株の空売りは信用売り
        self.assertEqual(s.account(costs).cash, 50_000)  # 建てても現金は動かない
        s.advance(b, 100, "", costs, mode="open")  # 120円で買い (両建て)
        a = s.account(costs)
        self.assertEqual((a.side(1), a.side(-1), a.cash), ((100, 120), (100, 100), 38_000))
        self.assertEqual(a.equity(120), 38_000 + 12_000 - 2_000)
        s.advance(b, 100, "", costs, mode="close")  # 80円で買い戻し
        a = s.account(costs)
        fee = costs.carry(False, 10_000, 3)  # 貸株料。建てた日から買い戻した日まで3日
        self.assertEqual((a.side(1)[0], a.side(-1)[0], a.realized), (100, 0, 2000))
        self.assertAlmostEqual(a.cash, 40_000 - fee)
        with self.assertRaises(ValueError):
            s.advance(b, 100, "", costs, mode="close")
        self.assertIn("保証金", s.advance(b, -10_000, "", costs, mode="open").rejected)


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
        self.assertEqual(texts[2:], ["ここを練習開始日とする", "架空資金の入金…", "予約注文…", "条件で進める…", "取引終了"])
        self.assertFalse(menu.actions()[-1].isEnabled())
        self.assertFalse(self.win.action_box.isVisible())
        practice.ask_funds()  # 始める前に資金を決める
        practice._ask_amount = lambda title, initial: self.fail("資金を聞き直さない")
        menu.actions()[4].trigger()
        self.assertEqual(practice.session.start, date.isoformat())
        self.assertEqual(practice.session.deposits[0][1], 500_000)
        self.assertEqual(len(chart.data), 141)
        self.assertTrue(self.win.action_box.isVisible())

    def test_unrealized_gain_is_at_the_top_of_the_box(self):
        self.pick("7203")
        practice, box = self.win.practice, self.win.action_box
        practice.start(self.win.chart.data.dates[100], 10_000_000)
        self.assertIn("保有なし", box.gain.text())
        practice.set_order(1, 100, "open")
        practice.next_day()
        practice.next_day()
        price, rate = practice.latest_price()
        gain = round(practice.session.account(practice.costs).unrealized(price, rate))
        self.assertNotEqual(gain, 0)
        self.assertIn(f"{gain:+,}円", box.gain.text())
        self.assertIn("含み益" if gain > 0 else "含み損", box.gain.text())
        self.assertLess(box.gain.y(), box.title.y())
        self.assertLess(box.title.y(), box.buttons["next"].y())
        practice.close_all(1)
        practice.next_day()
        self.assertIn("保有なし", box.gain.text())

    def test_box_always_shows_every_holding_at_the_bottom(self):
        self.start()
        practice, box = self.win.practice, self.win.action_box
        self.win.resize(1300, 900)
        self.app.processEvents()

        def check(count):
            self.app.processEvents()
            self.assertEqual(len(box.held.lots), count)
            self.assertTrue(box.held.isVisible())
            self.assertGreater(box.held.geometry().top(), box.finish.geometry().bottom())    # いちばん下
            self.assertLessEqual(box.geometry().bottom(), self.win.chart.height())

        check(0)
        self.assertIn("なし", box.held.label.text())
        for side, mode in ((1, "open"), (-1, "open")):
            practice.set_order(side, 100, mode)
            practice.next_day()
        check(2)
        text = box.held.label.text()
        for part in ("現物買い 100株", "信用売り 100株", "で信用売り", "font-size:22px"):
            self.assertIn(part, text)
        a = practice.session.account(practice.costs)
        price, rate = practice.latest_price()
        self.assertAlmostEqual(sum(lot[4] for lot in box.held.lots), a.unrealized(price, rate))
        box.buttons["sell"].click()                                  # 続きの欄を開いている間も出ている
        check(2)
        box.choices["held"].click()
        check(2)
        box.open("")
        for _ in range(8):
            practice.set_order(1, 100, "open")
            practice.next_day()
        check(10)                                                    # 多いときは字を小さくし、全部を残す
        self.assertNotIn("font-size:22px", box.held.label.text())
        self.assertEqual(box.held.label.text().count("買い 100株"), 9)
        self.assertIn("10件", box.held.label.text())
        self.assertNotIn("上下に動かせます", box.held.label.text())    # この高さなら全部見えている
        self.assertEqual(box.held.verticalScrollBar().maximum(), 0)
        self.win.resize(1300, 620)
        check(10)
        self.assertIn("上下に動かせます", box.held.label.text())       # 隠れるときは、そう書く
        self.assertGreater(box.held.verticalScrollBar().maximum(), 0)
        self.win.resize(1300, 900)
        practice.close_all(1)
        practice.next_day()
        check(1)
        practice.previous_day()
        check(10)

    def test_box_shows_total_profit_above_the_open_profit(self):
        self.start()
        practice, box = self.win.practice, self.win.action_box
        self.assertIn("全体の損益", box.total.text())
        self.assertIn(">0円<", box.total.text())
        practice.set_order(1, 200, "open")
        practice.next_day()
        practice.next_day()
        practice.set_order(-1, 100, "close")
        practice.next_day()
        a = practice.session.account(practice.costs)
        price, rate = practice.latest_price()
        total = a.realized + a.unrealized(price, rate)
        self.assertNotEqual(round(total), round(a.unrealized(price, rate)))       # 確定した分も入る
        self.assertIn(f">{total:+,.0f}円<", box.total.text())
        self.assertIn("font-size:32px", box.total.text())                         # 含み損益と同じ大きさ
        self.assertIn("font-size:32px", box.gain.text())
        self.assertLess(box.total.geometry().bottom(), box.gain.geometry().top() + 1)
        practice.close_all(1)
        practice.next_day()
        self.assertIn("保有なし", box.gain.text())                                 # 建玉がなくても残る
        realized = practice.session.account(practice.costs).realized
        self.assertIn(f">{realized:+,.0f}円<", box.total.text())
        box.open("buy")
        self.assertTrue(box.total.isVisible())

    def test_action_box_buys_and_sells_a_held_lot(self):
        self.start()
        practice, box = self.win.practice, self.win.action_box
        buttons = box.buttons
        self.assertLess(buttons["back"].x(), buttons["next"].x())
        buttons["buy"].click()
        box.choices["new"].click()  # 現物で買う
        box.quantity.setValue(200)
        box.choices["ok"].click()
        day = next(b.date for b in practice.store.bars(practice.session.symbol)
                   if b.date > practice.session.current_date)
        for label in (box.order, practice.panel.order_label):  # いつ、いくつ約定するか
            self.assertEqual(label.text(),
                             f"次の日（{day.month}/{day.day} {'月火水木金土日'[day.weekday()]}）の始値で\n買い 200株")
        buttons["next"].click()
        buttons["buy"].click()
        box.choices["new"].click()
        box.choices["ok"].click()
        buttons["next"].click()
        lots = practice.holdings(1)
        self.assertEqual([l[1] for l in lots], [200, 100])
        buttons["sell"].click()
        box.choices["held"].click()
        self.assertEqual(len(box.rows), 2)
        self.app.processEvents()
        self.assertGreaterEqual(box.height(), box.sizeHint().height())  # 部品が重ならない
        self.assertFalse(box.rows[0].geometry().intersects(box.rows[1].geometry()))
        box.rows[1].quantity.setValue(100)
        QTest.mouseClick(box.rows[1], LEFT)
        self.assertIn("分 100", box.order.text())
        buttons["sell"].click()  # 別の分を足す
        box.choices["held"].click()
        box.rows[0].quantity.setValue(100)
        QTest.mouseClick(box.rows[0], LEFT)
        self.assertEqual(practice.panel.quantity.value(), 200)
        buttons["next"].click()
        self.assertEqual([l[:2] for l in practice.holdings(1)], [[lots[0][0], 100]])
        days = len(self.win.chart.data)
        buttons["back"].click()
        self.assertEqual(len(self.win.chart.data), days - 1)
        buttons["sell"].click()
        box.choices["held"].click()
        box.choices["all"].click()
        self.assertEqual(practice.panel.quantity.value(), 300)
        buttons["next"].click()
        self.assertEqual(practice.holdings(1), [])

    def test_new_sell_and_buy_back(self):
        self.start()
        practice, box = self.win.practice, self.win.action_box
        box.buttons["sell"].click()
        self.assertFalse(box.choices["held"].isEnabled())
        box.choices["new"].click()
        box.choices["ok"].click()
        self.assertIn("信用売り 100", box.order.text())
        box.buttons["next"].click()
        self.assertEqual(practice.session.days[-1].action, "信用売り")
        self.assertEqual(len(practice.holdings(-1)), 1)
        box.buttons["buy"].click()
        box.choices["cover"].click()
        box.choices["all"].click()
        box.buttons["next"].click()
        a = practice.session.account(practice.costs)
        self.assertEqual((a.lots, a.realized), ([], -100))  # 始値が1円ずつ上がるので損
        self.assertGreater(a.interest, 0)                   # 貸株料

    def test_short_of_funds_is_shown_by_the_quantity(self):
        self.start()
        practice, box = self.win.practice, self.win.action_box
        balloon = practice.balloon
        price = practice.latest_price()[0]
        cash = practice.session.account(practice.costs).cash
        for name, word in (("sell", "売れる"), ("buy", "買える")):
            share = 0.3 if name == "sell" else 1  # 信用売りは代金の30%の保証金で建てる
            most = int(cash / (price * share)) // 100 * 100
            box.buttons[name].click()
            box.choices["new"].click()
            box.quantity.setValue(most)
            self.assertFalse(balloon.isVisible())
            self.assertTrue(box.choices["ok"].isEnabled())
            box.quantity.setValue(most + 100)
            self.assertTrue(balloon.isVisible())
            self.assertIn("資金が足りません", balloon.text())
            self.assertIn(f"{word}のは、<b>最大 {most:,}株", balloon.text())
            self.assertFalse(box.choices["ok"].isEnabled())
            box._confirm(*box.asking)
            self.assertEqual(practice.panel.quantity.value(), 0)   # 注文は入らない
            before = balloon.pos()
            box.move(box.x() + 20, box.y())
            self.assertEqual(balloon.x(), before.x() + 20)         # 箱について動く
            box.open("")
            self.assertFalse(balloon.isVisible())
        box.buttons["buy"].click()
        box.choices["new"].click()
        box.quantity.setValue(most + 100)
        self.assertTrue(balloon.isVisible())
        practice.deposit(price * 100)                              # 入金すると、そのまま決定できる
        self.assertFalse(balloon.isVisible())
        self.assertTrue(box.choices["ok"].isEnabled())
        box.open("")
        most += 100
        # 右下の欄で入れたときも出て、取り消すと消える
        practice.set_order(-1, most * 10, "open", credit=True)
        self.assertTrue(balloon.isVisible())
        practice.next_day()
        self.assertTrue(practice.session.days[-1].rejected.startswith("資金が足りません"))
        self.assertIn("約定しませんでした", balloon.text())
        self.assertTrue(balloon.isVisible())
        practice.clear_order()
        self.assertFalse(balloon.isVisible())
        practice.add_order(-1)
        self.assertIn("新規に売る", balloon.text())                # s キーは保有の売り
        practice.clear_order()

    def test_finish_returns_to_the_initial_state(self):
        self.start()
        practice, box = self.win.practice, self.win.action_box
        practice.add_order(1)
        practice.next_day()
        practice._confirm = lambda text: True
        box.finish.click()
        self.assertIsNone(practice.session)
        self.assertFalse(box.isVisible())
        self.assertEqual(len(self.win.chart.data), 200)
        self.assertEqual(self.win.practice_labels[1].text(), "現金：―")
        self.assertTrue(practice.files.load_all()[0].ended)

    def test_moving_averages_stop_at_ten(self):
        import kabutrainer.ui.main_window as mw
        shown = []
        original = mw.QtWidgets.QMessageBox.information
        mw.QtWidgets.QMessageBox.information = lambda *a: shown.append(a)
        try:
            self.assertEqual(sum(i.key == "sma" for i in self.win.chart.indicators), 3)
            for key in ["sma", "ema", "wma"] * 3:
                self.win.add_indicator(key)
        finally:
            mw.QtWidgets.QMessageBox.information = original
        averages = [i for i in self.win.chart.indicators if i.key in ("sma", "ema", "wma")]
        self.assertEqual((len(averages), len({i.colors[0] for i in averages}), len(shown)), (10, 10, 2))


# 画面の土台だけを借りる。練習側のテストを二重に走らせない
for _name in [n for n in dir(TestPracticeScreen) if n.startswith("test_")]:
    if _name not in TestOperations.__dict__:
        setattr(TestOperations, _name, None)
del TestPracticeScreen


if __name__ == "__main__":
    unittest.main()
