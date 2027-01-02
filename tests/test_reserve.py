"""予約注文（指値・逆指値）と、条件で進める。"""
from __future__ import annotations

import json
import unittest

from test_practice import TestPracticeScreen, bars, session  # QT_QPA_PLATFORM もここで決まる

from PySide6 import QtCore

from kabutrainer import drawings as dr
from kabutrainer import indicators as ind
from kabutrainer import jump as jp
from kabutrainer import practice as pr
from kabutrainer.data.store import Bar


def ohlc(rows, start=None):
    """(始値, 高値, 安値, 終値) の列から日足を作る。"""
    base = bars([0] * len(rows), **({"start": start} if start else {}))
    return [Bar(b.date, o, h, l, c, 1000) for b, (o, h, l, c) in zip(base, rows)]


class TestReserve(unittest.TestCase):
    def test_limit_buy_fills_when_price_comes_down(self):
        costs = pr.Costs()
        b = ohlc([(100, 101, 99, 100), (100, 102, 98, 101), (99, 100, 94, 95), (95, 96, 90, 92)])
        s = session()
        s.place(100, pr.LIMIT, 95, "open", costs)
        s.advance(b, 0, "", costs)   # 安値 98: まだ
        self.assertEqual(len(s.waiting()), 1)
        s.advance(b, 0, "", costs)   # 安値 94: 95 で約定
        r = s.reserves[0]
        self.assertEqual((r.fill_date, r.fill_price, r.rejected), (b[2].date.isoformat(), 95, ""))
        a = s.account(costs)
        self.assertEqual((a.qty, a.cash), (100, 1_000_000 - 9_500))
        self.assertEqual(s.settled_on(s.current), [r])

    def test_gap_fills_at_open(self):
        costs = pr.Costs()
        b = ohlc([(100, 101, 99, 100), (90, 91, 88, 89)])
        s = session()
        s.place(100, pr.LIMIT, 95, "open", costs)
        s.advance(b, 0, "", costs)
        self.assertEqual(s.reserves[0].fill_price, 90)  # 窓を開けて下がったので始値

    def test_stop_loss_and_take_profit_one_cancels_the_other(self):
        costs = pr.Costs()
        b = ohlc([(100, 101, 99, 100), (100, 101, 99, 100), (100, 103, 97, 98), (98, 112, 97, 110)])
        s = session()
        s.advance(b, 100, "", costs)                           # 100 で 100株
        s.place(-100, pr.STOP, 97, "close", costs)             # 損切り
        s.place(-100, pr.LIMIT, 110, "close", costs)           # 利確
        s.advance(b, 0, "", costs)                             # 安値 97 に届く
        stop, take = s.reserves
        self.assertEqual((stop.fill_price, stop.rejected), (97, ""))
        self.assertEqual(take.why, "決済する建玉がなくなりました")
        self.assertEqual(s.account(costs).realized, -300)
        s.advance(b, 0, "", costs)
        self.assertEqual(s.account(costs).qty, 0)              # 利確は約定しない

    def test_both_touched_in_one_bar_takes_the_stop_first(self):
        costs = pr.Costs()
        b = ohlc([(100, 101, 99, 100), (100, 101, 99, 100), (100, 115, 90, 100)])
        s = session()
        s.advance(b, 100, "", costs)
        s.place(-100, pr.LIMIT, 110, "close", costs)
        s.place(-100, pr.STOP, 95, "close", costs)
        s.advance(b, 0, "", costs)
        self.assertEqual(s.account(costs).realized, -500)

    def test_reserve_sees_the_market_order_of_the_same_bar(self):
        costs = pr.Costs()
        b = ohlc([(100, 101, 99, 100), (100, 110, 99, 105)])
        s = session(cash=12_000)
        s.place(100, pr.STOP, 105, "open", costs)
        day = s.advance(b, 100, "", costs)        # 始値 100 で買い、105 で逆指値の買い
        self.assertEqual(day.rejected, "")
        self.assertIn("資金", s.reserves[0].rejected)  # 残りの現金 2,000円では買えない
        self.assertEqual(s.account(costs).qty, 100)

    def test_back_undoes_fills_and_removes_later_reserves(self):
        costs = pr.Costs()
        b = ohlc([(100, 101, 99, 100), (100, 101, 90, 95), (95, 96, 94, 95), (95, 96, 94, 95)])
        s = session()
        s.place(100, pr.LIMIT, 92, "open", costs)
        s.advance(b, 0, "", costs)
        s.place(-100, pr.LIMIT, 99, "close", costs)
        s.back()
        self.assertEqual(len(s.reserves), 1)
        self.assertTrue(s.reserves[0].waiting)
        self.assertEqual(s.account(costs).qty, 0)
        s.cancel(s.reserves[0].id)
        s.advance(b, 0, "", costs)
        self.assertEqual(s.account(costs).qty, 0)
        s.back()
        self.assertEqual(s.reserves[0].why, "取り消し")  # 戻った日に取り消したので、そのまま

    def test_refused_reserves(self):
        costs = pr.Costs()
        s = session()
        for args in ((150, pr.LIMIT, 100, "open"), (100, "x", 100, "open"), (100, pr.LIMIT, 0, "open"),
                     (-100, pr.STOP, 90, "close"), (0, pr.LIMIT, 100, "open")):
            with self.assertRaises(ValueError):
                s.place(*args, costs)
        self.assertEqual(s.reserves, [])

    def test_fx_short_stop_with_spread(self):
        costs = pr.Costs(spreads={"USDJPY=X": 2.0})
        b = ohlc([(150, 150.5, 149.5, 150), (150, 150.5, 149.5, 150), (150, 152, 149.9, 151.5)])
        s = session("fx", cash=300_000)
        s.advance(b, -1000, "", costs, mode="open")
        s.place(1000, pr.STOP, 151, "close", costs)
        s.advance(b, 0, "", costs)
        r = s.reserves[0]
        self.assertAlmostEqual(r.fill_price, 151.01)
        self.assertEqual(s.account(costs).qty, 0)

    def test_save_round_trip_and_old_format(self):
        costs = pr.Costs()
        s = session()
        self.assertNotIn("reserves", s.to_dict())
        self.assertEqual(s.to_dict()["version"], 1)
        s.place(100, pr.LIMIT, 95, "open", costs, "押し目")
        data = json.loads(json.dumps(s.to_dict()))
        self.assertEqual(data["version"], 3)
        self.assertEqual(pr.Session.from_dict(data), s)

    def test_export_text_lists_reserves(self):
        costs = pr.Costs()
        b = ohlc([(100, 101, 99, 100), (100, 101, 94, 95), (95, 96, 94, 95)])
        s = session()
        s.place(100, pr.LIMIT, 95, "open", costs, "押し目")
        s.place(100, pr.STOP, 120, "open", costs)
        s.advance(b, 0, "", costs)
        text = pr.export_text(s, b, costs)
        self.assertIn("2026-01-05 に 指値買い 100（95）を予約 → 2026-01-06 に 95で約定", text)
        self.assertIn("理由: 押し目", text)
        self.assertIn("予約中", text)


class TestJump(unittest.TestCase):
    def test_touch_horizontal_and_trend_line(self):
        b = ohlc([(100, 101, 99, 100)] * 5 + [(100, 106, 99, 105)])
        h = dr.Shape(dr.HLINE, [(b[0].date, 105.5)])
        self.assertEqual(jp.touched([h], b[:5]), [])
        self.assertEqual(len(jp.touched([h], b)), 1)
        # 0本目 90 から 1本目 92 へ、右へ延ばすと 5本目で 100
        line = dr.Shape(dr.LINE, [(b[0].date, 90), (b[1].date, 92)])
        self.assertAlmostEqual(jp.line_price(line, [x.date for x in b], 5), 100)
        self.assertEqual(len(jp.touched([line], b)), 1)

    def test_average_cross(self):
        closes = [10] * 10 + [9, 8, 7, 6, 5, 20]
        b = ohlc([(c, c + 1, c - 1, c) for c in closes])
        lines = [ind.Indicator.new("sma", period=2), ind.Indicator.new("sma", period=5)]
        self.assertEqual(jp.crossed(lines, b[:-1]), [])
        self.assertEqual(len(jp.crossed(lines, b)), 1)

    def test_run_stops_when_reserve_fills(self):
        costs = pr.Costs()
        rows = [(100, 101, 99, 100)] * 10 + [(100, 101, 90, 95)] + [(95, 96, 94, 95)] * 5
        b = ohlc(rows)
        s = session()
        s.place(100, pr.LIMIT, 92, "open", costs)
        cond = jp.Conditions(fill=True, touch=False, most=50)

        def stop(sess):
            done = [r.action for r in sess.settled_on(sess.current)]
            return jp.check(cond, done, [], [], [x for x in b if x.date <= sess.current_date])

        count, reason = s.run(b, costs, stop, cond.most)
        self.assertEqual(count, 10)
        self.assertIn("予約注文", reason)
        self.assertEqual(s.current, b[10].date.isoformat())
        count, reason = s.run(b, costs, stop, 3)
        self.assertEqual((count, reason), (3, "3本進みました"))
        count, reason = s.run(b, costs, stop, 50)
        self.assertEqual(count, 2)
        self.assertIn("データ", reason)

    def test_conditions_from_saved_settings(self):
        c = jp.Conditions.from_dict({"fill": False, "most": "5000", "x": 1})
        self.assertEqual((c.fill, c.touch, c.most), (False, True, 1000))


class TestReserveScreen(TestPracticeScreen):
    def test_place_from_box_then_run_until_filled(self):
        self.start()
        p, box = self.win.practice, self.win.action_box
        box.open("reserve")
        box.kind.setCurrentIndex(0)               # 指値で買う
        box.price.setValue(p.latest_price()[0] + 3)  # 上にあれば次の足で約定する
        box.amount.setValue(200)
        box.choices["place"].click()
        self.app.processEvents()
        self.assertEqual(len(p.waiting()), 1)
        self.assertEqual(len(self.win.chart.reserve_lines), 1)
        self.assertIn("予約中の注文：1件", box.held.label.text())
        p.run_until(jp.Conditions(fill=True, touch=False, most=20))
        self.app.processEvents()
        self.assertEqual(p.waiting(), [])
        self.assertEqual(self.win.chart.reserve_lines, [])
        self.assertEqual(p.session.account(p.costs).qty, 200)
        self.assertIn("止まりました", self.win.status.text())
        self.assertEqual(self.warnings, [])

    def test_cancel_from_box(self):
        self.start()
        p, box = self.win.practice, self.win.action_box
        box.open("reserve")
        box.kind.setCurrentIndex(1)  # 逆指値で買う
        box.price.setValue(1000)
        box.choices["place"].click()
        rid = p.waiting()[0].id
        box.choices[f"cancel-{rid}"].click()
        self.app.processEvents()
        self.assertEqual(p.waiting(), [])
        self.key(QtCore.Qt.Key.Key_Right)
        self.assertEqual(p.session.reserves[0].why, "取り消し")

    def test_sell_reserve_offers_holdings(self):
        self.start()
        p, box = self.win.practice, self.win.action_box
        p.set_order(1, 300, "open")
        self.key(QtCore.Qt.Key.Key_Right)
        box.open("reserve")
        box.kind.setCurrentIndex(3)  # 逆指値で売る
        self.assertEqual(box.mode.currentData(), ("close", False))
        self.assertEqual(box.amount.value(), 300)


if __name__ == "__main__":
    unittest.main()
