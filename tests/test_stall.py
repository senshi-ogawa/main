"""停滞（もみ合い）の線のテスト。"""
from __future__ import annotations

import unittest

import numpy as np
from test_practice import TestPracticeScreen, bars, session

from kabutrainer import method as md
from kabutrainer import method_text as mt
from kabutrainer import practice as pr
from kabutrainer import rules as rl
from kabutrainer import stall
from kabutrainer.chart_data import ChartData

COSTS = pr.Costs()
FALL = [1000 - 10 * n for n in range(30)]                                   # 1000 から 710 まで下げる
FLAT = [706, 714, 704, 712, 702, 715, 705, 713, 703, 711, 706, 714, 704, 712]
RISE = [740, 760, 780, 800, 820, 840]


def data(prices):
    return ChartData.from_bars(bars(prices))


class TestFind(unittest.TestCase):
    def test_finds_the_flat_part_and_the_break(self):
        d = data(FALL + FLAT + RISE)
        found = stall.find(d)
        self.assertEqual(len(found), 1)
        s = found[0]
        self.assertGreaterEqual(s.start, 25)
        self.assertEqual((s.end, s.broke), (len(FALL + FLAT), 1))            # 最初に大きく上げた日
        self.assertTrue(np.all((d.close[s.start:s.end] >= s.low) & (d.close[s.start:s.end] <= s.high)))
        self.assertEqual(stall.find(data(FALL + FLAT + [660, 640]))[0].broke, -1)

    def test_steady_moves_are_not_stalls(self):
        self.assertEqual(stall.find(data(FALL)), [])
        self.assertEqual(stall.find(data([700 + 8 * n for n in range(60)])), [])
        self.assertEqual(stall.find(data([700] * 5)), [])
        self.assertEqual(stall.find(data([])), [])

    def test_future_prices_do_not_move_the_lines(self):
        """1日ずつ見たときの線と、最後にまとめて見たときの線が同じ。"""
        rng = np.random.default_rng(3)
        prices = list(1000 + np.cumsum(rng.normal(0, 6, 300)).round())
        whole = stall.levels(data(prices))
        self.assertTrue(np.isfinite(whole[0]).any())
        for n in range(20, len(prices) + 1, 7):
            part = stall.levels(data(prices[:n]))
            for a, b in zip(part, whole):
                np.testing.assert_allclose(a, b[:n])

    def test_words(self):
        now = stall.current(data(FALL + FLAT))
        self.assertIn("停滞中です", stall.describe(now, 1))
        self.assertIn("上に抜けました", stall.describe(stall.current(data(FALL + FLAT + RISE[:1])), 1))
        self.assertIsNone(stall.current(data(FALL + FLAT + RISE)))
        self.assertEqual(stall.describe(None, 1), "")

    def test_as_a_signal(self):
        prices = FALL + FLAT + RISE
        series, day = rl.Series(data(prices)), len(FALL + FLAT)
        for op in ("gt", "cross_up"):
            signal = rl.Signal("close", 0, op, "stall_high", 0)
            self.assertIs(bool(rl.condition(signal, series, day, 0, 0)), True)
            for other in (10, day - 1, day + 1):                             # 停滞していない日と、抜ける前後は出ない
                self.assertIs(rl.condition(signal, series, other, 0, 0), False)
        self.assertEqual(signal.text, "終値 が もみ合いの上限 を上に抜けた")
        method = rl.Method("抜けたら買う", steps=[rl.Step(signal)] + [rl.Step() for _ in range(5)])
        b = bars(prices)
        s = session(start=b[day - 1].date)
        look = lambda order: md.review(s, [x for x in b if x.date <= s.current_date], COSTS, method, order, "open").today
        self.assertIn("まだ出ていません", look(100)[0])
        s.advance(b, 0, "", COSTS)
        self.assertEqual(look(100), [])
        self.assertIn("合図が出ています", look(0)[0])
        text = mt.write(method, rl.Rulebook(), [], lambda _s: b, COSTS, lambda s: None, False)
        self.assertIn("もみ合いの上限・下限は、終値が12日間", text)
        self.assertNotIn("もみ合いの上限・下限は", mt.write(rl.sample_method(), rl.Rulebook(), [], lambda _s: b, COSTS, None, False))


class TestStallScreen(TestPracticeScreen):
    def test_lines_and_switch(self):
        win, chart = self.win, self.win.chart
        chart.set_data(data(FALL + FLAT))
        before = chart.price.viewRange()
        self.assertEqual(len(chart.stall_items), 4)                          # 点線、実線、帯、札
        self.assertIn("停滞中", chart.stall_items[3].toPlainText())
        win.set_show_stalls(False)
        self.assertEqual(chart.stall_items, [])
        self.assertEqual(win.settings.value("show_stalls"), "false")
        self.assertEqual(chart.price.viewRange(), before)                    # 出しても消しても、範囲は変わらない
        chart.set_data(data(FALL + FLAT + RISE[:2]))
        self.assertEqual(chart.stall_items, [])
        win.set_show_stalls(True)
        self.assertIn("上に抜けた", chart.stall_items[3].toPlainText())
        chart.set_data(data(FALL + FLAT + RISE + [860, 880, 900]))
        self.assertEqual(len(chart.stall_items), 2)                          # 日がたつと札は消え、線だけ残る
        chart.set_data(None)
        win.set_show_stalls(True)


for _name in [n for n in dir(TestPracticeScreen) if n.startswith("test_")]:
    setattr(TestStallScreen, _name, None)
del TestPracticeScreen


if __name__ == "__main__":
    unittest.main()
