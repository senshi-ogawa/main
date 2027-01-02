"""株の信用取引（信用買い・信用売り）。"""
import json
import unittest

from test_practice import TestPracticeScreen, bars, session  # QT_QPA_PLATFORM もここで決まる

from kabutrainer import position as ps
from kabutrainer import practice as pr


class TestCredit(unittest.TestCase):
    def test_credit_buy_moves_no_cash_and_pays_interest(self):
        s, b, costs = session(), bars([1000, 1000, 1100, 1200, 1200]), pr.Costs()
        day = s.advance(b, 1000, "", costs, mode="open", credit=True)   # 1000円で信用買い 1,000株
        self.assertEqual((day.action, day.rejected), ("信用買い", ""))
        a = s.account(costs)
        self.assertEqual(a.cash, 1_000_000)                      # 建てても現金は動かない
        self.assertEqual((a.side(1, True), a.side(1, False)), ((1000, 1000), (0, 0.0)))
        self.assertEqual(a.equity(1100), 1_000_000 + 100_000)
        self.assertEqual(a.margin(1000), pr.Margin(1_000_000, 1_000_000))
        s.advance(b, -1000, "", costs, mode="close", credit=True)  # 1100円で返済売り
        a = s.account(costs)
        self.assertEqual(s.days[-1].action, "返済売り")
        interest = 1_000_000 * 0.028 * 2 / 365                   # 1/6 から 1/7 まで、両端で2日
        self.assertAlmostEqual(a.interest, interest)
        self.assertAlmostEqual(a.cash, 1_000_000 + 100_000 - interest)
        self.assertEqual((a.lots, a.realized), ([], 100_000))
        self.assertIn("信用の金利・貸株料", pr.export_text(s, b, costs))

    def test_leverage_is_the_margin_rate(self):
        s, b, costs = session(cash=300_000), bars([1000] * 5), pr.Costs()
        # 30万円の保証金で、30%なら100万円まで建てられる
        self.assertIsNone(s.shortage(1000, "open", 1000, 1.0, costs, credit=True))
        lack = s.shortage(1100, "open", 1000, 1.0, costs, credit=True)
        self.assertEqual(lack.most, 1000)
        self.assertEqual(s.advance(b, 1100, "", costs, mode="open", credit=True).rejected[:8], "資金が足りません")
        self.assertEqual(s.advance(b, 1000, "", costs, mode="open", credit=True).rejected, "")
        # 信用の建玉の保証金が要るので、現物はもう買えない
        self.assertIn("現金の不足", s.advance(b, 100, "", costs, mode="open").rejected)
        # 現物の売りでは、信用買いは売れない
        self.assertIn("保有", s.advance(b, -100, "", costs).rejected)

    def test_minimum_deposit(self):
        s, b, costs = session(cash=200_000), bars([100] * 4), pr.Costs()
        self.assertIn("300,000円以上", s.advance(b, 100, "", costs, mode="open", credit=True).rejected)
        self.assertIn("300,000円以上", s.advance(b, -100, "", costs, mode="open").rejected)
        self.assertEqual(s.advance(b, 100, "", costs, mode="open").rejected, "")  # 現物は買える

    def test_cash_and_credit_buys_are_separate_lots(self):
        s, b, costs = session(), bars([100, 100, 100, 120, 120, 120]), pr.Costs()
        s.advance(b, 100, "", costs, mode="open")                 # 現物
        s.advance(b, 200, "", costs, mode="open", credit=True)    # 信用買い
        s.advance(b, -300, "", costs, mode="open")                # 信用売りで両建て
        a = s.account(costs)
        self.assertEqual((a.side(1, False)[0], a.side(1, True)[0], a.side(-1)[0]), (100, 200, 300))
        self.assertEqual(pr.holdings_text(a), "買い 100（取得 100）／信用買い 200（取得 100）／信用売り 300（取得 120）")
        with self.assertRaises(ValueError):                       # 返済売りは信用買いの分まで
            s.advance(b, -300, "", costs, mode="close", credit=True)
        s.advance(b, -200, "", costs, mode="close", credit=True)
        a = s.account(costs)
        self.assertEqual((a.side(1, False)[0], a.side(1, True)[0]), (100, 0))
        self.assertEqual(a.cash, 1_000_000 - 10_000 + 200 * 20 - costs.carry(True, 20_000, 3))

    def test_margin_call_ratio(self):
        s, b, costs = session(cash=300_000), bars([1000, 1000, 800, 800]), pr.Costs()
        s.advance(b, 1000, "", costs, mode="open", credit=True)
        m = s.account(costs).margin(790)                         # 21万円の含み損
        self.assertEqual((m.value, m.deposit), (1_000_000, 90_000))
        self.assertAlmostEqual(m.ratio, 9.0)

    def test_saved_file_keeps_credit_and_old_files_still_open(self):
        s, b, costs = session(), bars([100] * 4), pr.Costs()
        s.advance(b, 100, "", costs)
        plain = s.to_dict()
        self.assertEqual(plain["version"], 1)                     # 信用を使わなければ前の版のまま
        self.assertNotIn("credit", plain["days"][0])
        s.advance(b, 100, "", costs, mode="open", credit=True)
        s.place(-100, pr.LIMIT, 150, "close", costs, credit=True)
        data = json.loads(json.dumps(s.to_dict()))
        self.assertEqual(data["version"], pr.FORMAT_VERSION)
        again = pr.Session.from_dict(data)
        self.assertEqual(again, s)
        self.assertEqual(again.account(costs).side(1, True)[0], 100)
        self.assertEqual(again.reserves[0].action, "指値の返済売り")

    def test_reserve_repay_sell_fills(self):
        s, b, costs = session(), bars([100, 100, 100, 130, 130]), pr.Costs()
        s.advance(b, 100, "", costs, mode="open", credit=True)
        s.place(-100, pr.LIMIT, 120, "close", costs, credit=True)
        with self.assertRaises(ValueError):                       # 現物はないので、現物の売りの予約はできない
            s.place(-100, pr.LIMIT, 120, "close", costs)
        s.advance(b, 0, "", costs)
        s.advance(b, 0, "", costs)
        a = s.account(costs)
        self.assertEqual((a.lots, a.realized), ([], 100 * 30))   # 始値130で、窓を開けて約定

    def test_preview_sees_credit(self):
        s, costs = session(), pr.Costs()
        view = ps.preview(s, 100, "open", None, 100, 1.0, costs, credit=True)
        self.assertEqual(view.long, 100)


class TestCreditScreen(TestPracticeScreen):
    def test_buy_on_credit_and_repay(self):
        self.start()
        practice, box = self.win.practice, self.win.action_box
        box.buttons["buy"].click()
        box.choices["credit"].click()
        box.quantity.setValue(300)
        box.choices["ok"].click()
        self.assertIn("信用買い 300", box.order.text())
        box.buttons["next"].click()
        self.assertEqual(practice.session.days[-1].action, "信用買い")
        self.assertEqual(len(practice.holdings(1, True)), 1)
        self.assertIn("信用買い 300株", box.held.label.text())
        self.assertIn("維持率", practice.panel.summary.text())
        box.buttons["sell"].click()
        self.assertFalse(box.choices["held"].isEnabled())         # 現物はない
        box.choices["repay"].click()
        self.assertEqual(len(box.rows), 1)
        box.choices["all"].click()
        self.assertIn("返済売り 300", box.order.text())
        box.buttons["next"].click()
        a = practice.session.account(practice.costs)
        self.assertEqual(a.lots, [])
        self.assertGreater(a.interest, 0)

    def test_decide_buttons_are_colored(self):
        self.start()
        box = self.win.action_box
        box.buttons["sell"].click()
        box.choices["new"].click()                                # 信用で新規に売る
        self.assertIn("#1f6fc4", box.choices["ok"].styleSheet())  # 売りは青
        box.buttons["buy"].click()
        box.choices["new"].click()
        self.assertIn("#d6303a", box.choices["ok"].styleSheet())  # 買いは赤
        box.open("reserve")
        box.kind.setCurrentIndex(2)                               # 指値で売る
        self.assertIn("#1f6fc4", box.choices["place"].styleSheet())
        self.win.action_box.grab().save("/tmp/shot_reserve.png")
        box.buttons["sell"].click()
        box.choices["new"].click()
        box.grab().save("/tmp/shot_sell.png")

    def test_reserve_form_offers_credit(self):
        self.start()
        practice, box = self.win.practice, self.win.action_box
        box.open("reserve")
        box.kind.setCurrentIndex(0)                               # 指値で買う
        names = [box.mode.itemText(i) for i in range(box.mode.count())]
        self.assertEqual(names, ["現物で買う", "信用で買う（信用買い）"])
        box.mode.setCurrentIndex(1)
        box.price.setValue(practice.latest_price()[0] - 5)
        box.choices["place"].click()
        self.assertTrue(practice.waiting()[0].credit)
        self.assertIn("指値の信用買い", practice.reserve_label(practice.waiting()[0]))


if __name__ == "__main__":
    unittest.main()
