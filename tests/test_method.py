"""手法の型のテスト。"""
from __future__ import annotations

import datetime as dt
import json
import unittest

from test_practice import TestPracticeScreen, bars, session

from PySide6 import QtWidgets

from kabutrainer import method as md
from kabutrainer import practice as pr
from kabutrainer import rules as rl
from kabutrainer.ui import practice_controller as pc
from kabutrainer.ui.method_dialog import MethodDialog

COSTS = pr.Costs()


def look(s, b, method, order=0, mode=""):
    """今の練習日までの足で調べる。"""
    return md.review(s, [x for x in b if x.date <= s.current_date], COSTS, method, order, mode)


class TestMethod(unittest.TestCase):
    def test_follows_the_sample_from_start_to_end(self):
        """上げ、下げ、上げの値動きで、合図のとおりに動けば最後まで型どおり。"""
        prices = [1000] * 6 + [960, 930, 900, 870, 840, 810, 800, 830, 860, 890, 920, 950, 980, 1010, 1040]
        b, method = bars(prices), rl.sample_method()
        s = session(cash=1_000_000)
        seen = []
        while s.current_date < b[-1].date:
            r = look(s, b, method)
            plan = next((p for p in r.plans if p.met), None)
            if not s.days:
                plan = r.plans[0]
                self.assertEqual((plan.step, plan.order, plan.met), (1, 100, None))
            order = plan.order if plan else 0
            mode = ("close" if plan.step in rl.ALL_STEPS else "open") if plan else ""
            self.assertEqual(look(s, b, method, order, mode).today, [])
            if plan:
                seen.append(plan.step)
                self.assertTrue(plan.step == 1 or look(s, b, method).today)   # 見送ると、型と違う
            s.advance(b, order, "", COSTS, mode=mode)
            if plan and plan.step == 6:
                break
        self.assertEqual(seen[:4], [1, 2, 3, 4])
        self.assertEqual(seen[-1], 6)
        self.assertLessEqual(seen.count(5), method.max_units - 1)
        self.assertGreater(s.account(COSTS).realized, 0)
        days = look(s, b, method).days
        self.assertEqual(len(days), len(s.days))
        self.assertFalse(any(days.values()))

    def test_orders_off_the_method(self):
        b, method = bars([1000, 1000, 995, 990]), rl.sample_method()
        s = session(cash=1_000_000)
        self.assertEqual(look(s, b, method, 200).today, ["1 買う の数が型と違います（型は 100）"])
        self.assertEqual(look(s, b, method, -100, "open").today, ["今の段階の型にない注文です"])
        s.advance(b, 100, "", COSTS)
        early = look(s, b, method, -100, "open").today
        self.assertIn("含み損（%） が 3 以上", early[0])
        self.assertIn("まだ出ていません", early[0])

    def test_stop_condition_comes_first(self):
        b, method = bars([1000, 1000, 400, 400]), rl.sample_method()
        s = session(cash=200_000)
        s.advance(b, 100, "", COSTS)
        s.advance(b, 0, "", COSTS)
        r = look(s, b, method)
        self.assertTrue(r.stop)
        self.assertIn("やめる条件", r.today[0])
        self.assertEqual(look(s, b, method, -100, "close").today, [])
        self.assertTrue(look(s, b, method, 100, "open").today)
        method.stop_loss = 0
        self.assertFalse(look(s, b, method).stop)

    def test_future_prices_do_not_change_the_past(self):
        b, method = bars([1000, 1000, 960, 940, 980, 900, 1100]), rl.sample_method()
        s = session(cash=1_000_000)
        s.advance(b, 100, "", COSTS)
        for _ in range(3):
            s.advance(b, 0, "", COSTS)
        early = look(s, b, method).days
        s.advance(b, 0, "", COSTS)
        later = look(s, b, method).days
        self.assertEqual({k: later[k] for k in early}, early)

    def test_saving_and_old_files(self):
        book = rl.Rulebook(methods=[rl.sample_method(), rl.Method("自分の型")], method="")
        again = rl.Rulebook.from_dict(json.loads(json.dumps(book.to_dict())))
        self.assertEqual(again, book)
        old = book.to_dict()
        del old["methods"], old["method"]
        self.assertEqual(rl.Rulebook.from_dict(old).methods, [rl.sample_method()])
        again.merge(rl.Rulebook(methods=[rl.sample_method(), rl.Method("別の型")]))
        self.assertEqual([m.name for m in again.methods][1:], ["自分の型", "別の型"])
        broken = book.to_dict()
        broken["methods"][0]["steps"].pop()
        with self.assertRaises(ValueError):
            rl.Rulebook.from_dict(broken)
        text = rl.sample_method().as_text()
        self.assertIn("4. 買い戻す（売りを全部）: 終値 が 移動平均線 SMA 5日 より大きい とき", text)
        self.assertIn("やめる条件: 全体の損が入金額の10%以上", text)


class TestMethodScreen(TestPracticeScreen):
    def begin(self):
        self.win.search.setText("7203")
        self.win.search.returnPressed.emit()
        self.win.practice.start(self.win.chart.data.dates[100], 1_000_000)

    def test_advice_can_be_hidden(self):
        practice, panel = self.win.practice, self.win.practice.panel
        practice.toggle_advice()                                     # 練習していないときも切り替えられる
        practice.toggle_advice()
        self.begin()
        practice.set_order(1, 100, "open")
        shown = panel.position.text()
        hints = ("2 売りで守る", "建玉はありません", "まず少ない数で買い", "1 買う（買い 100株）",
                 "この注文は型どおりです", "参考：")
        for words in hints:
            self.assertIn(words, shown)
        panel.advice.click()
        hidden = panel.position.text()
        for words in hints:
            self.assertNotIn(words, hidden)
        for words in ("差し引き", "全体の損益", "損益ゼロの株価", "この注文が今日の終値で約定すると"):
            self.assertIn(words, hidden)
        self.assertEqual(panel.advice.text(), "助言を出す (a)")
        self.assertEqual(self.win.settings.value("show_advice"), "false")
        self.assertFalse(self.win.settings_dict()["show_advice"])
        practice.next_day()                                          # 次の日も隠れたまま
        self.assertNotIn("2 売りで守る", panel.position.text())
        method = practice.book.find_method("sample1")
        stopped = md.Review(None, [], True, ["数が違う"], {})
        self.assertIn("やめる条件", md.to_html(method, stopped, 100, "株", False))
        self.assertNotIn("型と違います", md.to_html(method, stopped, 100, "株", False))
        self.win.apply_settings({**self.win.settings_dict(), "show_advice": True})
        self.assertIn("2 売りで守る", panel.position.text())

    def test_panel_history_and_switching(self):
        self.begin()
        practice, panel = self.win.practice, self.win.practice.panel
        self.assertEqual((practice.session.method, panel.method.currentData()), ("sample1", "sample1"))
        self.assertIn("1 買う（買い 100株）：自分で判断", panel.position.text())
        practice.set_order(1, 200, "open")
        self.assertIn("型と違います", panel.position.text())
        practice.set_order(1, 100, "open")
        self.assertIn("この注文は型どおりです", panel.position.text())
        practice.next_day()
        row = panel.history.topLevelItem(0)
        self.assertEqual(row.text(6), "型どおり")
        self.assertIn("1日のうち1日", panel.position.text())
        self.assertFalse(panel.history.isColumnHidden(6))
        practice.choose_method("")
        self.assertTrue(panel.history.isColumnHidden(6))
        self.assertNotIn("売りで守る（売り", panel.position.text())
        self.assertEqual(practice.files.current().method, "")
        text = pr.export_text(practice.session, practice.store.bars("7203.T"), practice.costs, practice.book)
        self.assertNotIn("## 手法の型", text)
        practice.choose_method("sample1")
        text = pr.export_text(practice.session, practice.store.bars("7203.T"), practice.costs, practice.book)
        self.assertIn("## 手法の型\n手法の名前: 買いの損を売りで取り戻す（例）", text)

    def test_dialog(self):
        dialog = MethodDialog([rl.sample_method()], "sample1", self.win)
        dialog._store()
        self.assertEqual(dialog.methods, [rl.sample_method()])       # 開いて閉じるだけでは変わらない
        dialog.copy()
        self.assertEqual(dialog.list.count(), 2)
        dialog.name.setText("自分の型")
        row = dialog.steps[3]
        row.right.load("sma", 10)
        row.note.setText("10日線で")
        dialog.steps[1].own.setCurrentIndex(0)
        dialog.stop_loss.setValue(0)
        dialog.add()
        dialog.list.setCurrentRow(1)
        mine = dialog.methods[1]
        self.assertEqual((mine.name, mine.steps[3].signal.right_n, mine.steps[3].note, mine.steps[1].signal,
                          mine.stop_loss), ("自分の型", 10, "10日線で", None, 0))
        self.assertEqual(dialog.methods[0], rl.sample_method())      # 元の型はそのまま
        dialog.remove()
        self.assertEqual([m.name for m in dialog.methods], ["買いの損を売りで取り戻す（例）", "新しい手法"])
        dialog.remove()
        dialog.remove()
        self.assertEqual((dialog.methods, dialog.chosen, dialog.scroll.isEnabled()), ([], "", False))
        dialog.accept()

    def test_editing_judges_again(self):
        self.begin()
        practice = self.win.practice
        practice.set_order(1, 100, "open")
        practice.next_day()

        class Fake:
            def __init__(self, methods, chosen, parent):
                self.methods = methods
                methods[0].steps[0].units = 2

            def exec(self):
                return QtWidgets.QDialog.DialogCode.Accepted

        original, pc.MethodDialog = pc.MethodDialog, Fake
        try:
            practice.edit_methods()
        finally:
            pc.MethodDialog = original
        self.assertEqual(practice.panel.history.topLevelItem(0).text(6), "違う")
        self.assertEqual(rl.load_rulebook(practice.book_file).methods[0].steps[0].units, 2)


for _name in [n for n in dir(TestPracticeScreen) if n.startswith("test_")]:
    setattr(TestMethodScreen, _name, None)
del TestPracticeScreen


if __name__ == "__main__":
    unittest.main()
