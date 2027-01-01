"""手法の文章のテスト。"""
from __future__ import annotations

import unittest

from test_practice import TestPracticeScreen, bars, session

from PySide6 import QtWidgets

from kabutrainer import method_text as mt
from kabutrainer import practice as pr
from kabutrainer import rules as rl
from kabutrainer.ui.method_text_dialog import MethodTextDialog

COSTS = pr.Costs()
ONE = lambda d, opening: 1.0


def text(sessions, b, method, costs=COSTS, book=None, request=False, bars_of=None):
    return mt.write(method, book or rl.Rulebook(), sessions, bars_of or (lambda _s: b), costs, lambda s: ONE, request)


def run(b, orders, method="sample1", costs=COSTS):
    """orders は日ごとの (数量, 新規・決済, メモ)。"""
    s = session()
    s.method = method
    for order, mode, memo in orders:
        s.advance(b, order, memo, costs, mode=mode)
    return s


class TestText(unittest.TestCase):
    def setUp(self):
        self.method = rl.sample_method()

    def test_rounds_are_split_and_profit_is_net(self):
        costs = pr.Costs(tiers=[[10_000_000, 100]], tax=True, tax_rate=20.0, spreads={})
        b = bars([1000, 1000, 1100, 1100, 1100, 1000, 1000])
        s = run(b, [(100, "open", "一回目"), (-100, "close", ""), (0, "", ""), (100, "open", ""), (-100, "close", "")],
                costs=costs)
        found, _ = mt.tries(s, b, costs, self.method)
        self.assertEqual([(t.start, t.end, len(t.days)) for t in found],
                         [("2026-01-05", "2026-01-07", 2), ("2026-01-08", "2026-01-12", 2)])
        self.assertAlmostEqual(found[0].profit, (10_000 - 200) * 0.8)
        a = s.account(costs)
        self.assertAlmostEqual(sum(t.profit for t in found), a.cash - a.deposited)   # 足すと全体の損益になる
        self.assertLess(found[1].profit, 0)
        out = text([s], b, self.method, costs)
        self.assertIn("終わった回: 2回（勝ち1回、勝率50%", out)
        self.assertIn("理由: 一回目", out)
        self.assertIn("終わった回が2回と少ない", out)

    def test_open_round_and_deposit_are_not_counted_as_profit(self):
        b = bars([1000, 1000, 900, 900])
        s = run(b, [(100, "open", "")])
        s.deposit(500_000)
        s.advance(b, 0, "", COSTS)
        found, _ = mt.tries(s, b, COSTS, self.method)
        self.assertEqual((found[0].end, found[0].profit, found[0].worst), ("", -9_900, -9_900))
        out = text([s], b, self.method)
        self.assertIn("終わった回: 0回", out)
        self.assertIn("建玉が残っている回: 1回（今の損益の合計 -9,900円", out)

    def test_off_days_and_reasons(self):
        b = bars([1000, 1000, 1000, 1000])
        s = run(b, [(200, "open", ""), (-200, "close", "")])
        out = text([s], b, self.method)
        self.assertIn("1 買う の数が型と違います（型は 100）: 1日", out)
        self.assertIn("最後まで型どおりだった回: 0回", out)
        self.assertIn("型と違う日があった回: 1回", out)

    def test_only_sessions_with_this_method(self):
        b = bars([1000] * 4)
        mine, other = run(b, [(100, "open", "")]), run(b, [(100, "open", "")], method="")
        out = text([mine, other], b, self.method)
        self.assertIn("1回目", out)
        self.assertNotIn("2回目", out)
        self.assertIn("まだない", text([other], b, self.method))

    def test_warnings_about_hindsight_and_missing_data(self):
        b = bars([1000] * 5)
        first, again = run(b, [(100, "open", "")]), run(b, [(100, "open", ""), (0, "", "")])
        again.back()
        out = text([first, again], b, self.method)
        self.assertIn("1回は、前に練習したのと同じ銘柄の同じ時期と重なる", out)
        self.assertIn("「1日戻る」を合計1回使った", out)

        def missing(_symbol):
            raise KeyError("なし")
        self.assertIn("集計に入れられなかった練習が1件", text([first], b, self.method, bars_of=missing))

    def test_method_is_written_out(self):
        book = rl.Rulebook("決算前は買わない", [rl.Rule("max_buy", right_n=30)])
        out = text([], [], self.method, book=book, request=True)
        for part in ("# 手法：買いの損を売りで取り戻す（例）", "### 4. 買い戻す", "合図: 終値 が 移動平均線 SMA 5日 より大きい",
                     "すること: 売り建てを全部買い戻す", "合図: 決めていない（自分で判断する）", "最大3単元まで",
                     "全体の損が入金額の10%以上になったら", "決算前は買わない", "次の日の始値で約定", "記録にないことは推測せず"):
            self.assertIn(part, out)
        self.assertNotIn("記録にないことは推測せず", text([], [], self.method))

    def test_long_records_keep_the_newest(self):
        b = bars([1000] * 100)
        s = run(b, [(100, "open", ""), (-100, "close", "")] * 35)
        out = text([s], b, self.method)
        self.assertIn("全35回のうち、新しい時期の30回", out)
        self.assertNotIn("### 5回目", out)
        self.assertIn("### 35回目", out)
        self.assertNotIn("と少ない", out)


class TestTextScreen(TestPracticeScreen):
    def test_dialog_copies_the_current_practice(self):
        self.win.search.setText("7203")
        self.win.search.returnPressed.emit()
        practice = self.win.practice
        practice.start(self.win.chart.data.dates[100], 1_000_000)
        practice.set_order(1, 100, "open")
        practice.next_day()
        dialog = MethodTextDialog(practice.book.methods, "sample1", practice.method_text, self.win)
        self.assertIn("### 1回目：7203 トヨタ自動車", dialog.text.toPlainText())
        self.assertIn("答えてください", dialog.text.toPlainText())
        dialog.request.setChecked(False)
        self.assertTrue(dialog.text.toPlainText().startswith("# 手法："))
        dialog.copy_text()
        self.assertEqual(QtWidgets.QApplication.clipboard().text(), dialog.text.toPlainText())


for _name in [n for n in dir(TestPracticeScreen) if n.startswith("test_")]:
    setattr(TestTextScreen, _name, None)
del TestPracticeScreen


if __name__ == "__main__":
    unittest.main()
