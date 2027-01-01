"""撮影してAIに聞く機能のテスト。"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from test_practice import TestPracticeScreen, bars, session

from PySide6 import QtCore, QtGui, QtWidgets

from kabutrainer import ask_ai
from kabutrainer import practice as pr
from kabutrainer import rules as rl
from kabutrainer.chart_data import ChartData


class TestQuestion(unittest.TestCase):
    def setUp(self):
        self.data = ChartData.from_bars(bars([1000 + n for n in range(80)]))

    def write(self, chosen=("situation",), **more):
        return ask_ai.write(self.data, "7203 トヨタ自動車", 1, chosen, **more)

    def test_only_the_chosen_questions(self):
        out = self.write(("theories", "future"))
        self.assertLess(out.index("【今後の推移の案】"), out.index("【有名な分析手法への当てはめ】"))
        self.assertNotIn("【状況の分析】", out)
        self.assertIn("起こりそうなものから順に", out)
        self.assertIn("エリオット波動", out)
        self.assertIn("この停滞は？", self.write((), extra="この停滞は？"))

    def test_numbers(self):
        out = self.write()
        self.assertIn("7203 トヨタ自動車", out)
        rows = [line for line in out.splitlines() if line.count(",") == 5 and line[0].isdigit()]
        self.assertEqual(len(rows), 60)
        self.assertEqual(rows[-1], f"{self.data.dates[-1]:%Y/%m/%d},1079.0,1081.0,1077.0,1080.0,1000")
        self.assertNotIn("日の数字", self.write(numbers=False))

    def test_hidden_leaves_no_name_or_date(self):
        s = session(cash=3_000_000)
        s.advance(bars([1000, 1000, 1010]), 100, "", pr.Costs())
        held = ask_ai.holdings(s, pr.Costs(), 1011, 1.0, True)
        self.assertIn("買い 100株（1,000.0）", held)
        self.assertIn("+1,100円", held)
        out = self.write(tuple(ask_ai.QUESTIONS), hidden=True, held=held, method=rl.sample_method())
        for secret in ("7203", "トヨタ", "2026", "/0"):
            self.assertNotIn(secret, out)
        self.assertIn("59日前,", out)
        self.assertIn("最新,", out)
        self.assertIn("買いの損を売りで取り戻す", out)
        self.assertIn("2026-01-06", ask_ai.holdings(s, pr.Costs(), 1011, 1.0, False))


class TestAskScreen(TestPracticeScreen):
    def setUp(self):
        super().setUp()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name) / "撮影"

    def ask(self):
        dialog = self.win.ai_dialog()
        dialog.folder = self.folder
        return dialog

    def test_outside_practice(self):
        self.win.current = None
        self.assertIsNone(self.win.ai_dialog())
        self.win.search.setText("7203")
        self.win.search.returnPressed.emit()
        dialog = self.ask()
        self.assertFalse(dialog.hidden.isChecked())
        self.assertIn("トヨタ自動車", dialog.text.toPlainText())
        self.assertNotIn("今の建玉", dialog.text.toPlainText())

    def test_practice_hides_dates_and_hands_over_files(self):
        win, chart = self.win, self.win.chart
        win.resize(1200, 800)
        win.show()
        win.search.setText("7203")
        win.search.returnPressed.emit()
        win.practice.start(chart.data.dates[100], 1_000_000)
        win.practice.set_order(1, 100, "open")
        win.practice.next_day()
        self.app.processEvents()
        seen = []
        original = chart.grab
        chart.grab = lambda: seen.append((chart.info.text(), win.action_box.isVisible(),
                                          chart.panes[-1].date_axis.hidden)) or original()
        dialog = self.ask()
        day = f"{chart.data.dates[-1]:%Y/%m/%d}"
        self.assertTrue(dialog.hidden.isChecked())                       # 練習中は最初から伏せる
        self.assertNotIn(day, seen[-1][0])
        self.assertIn("最新", seen[-1][0])
        self.assertEqual(seen[-1][1:], (False, True))                    # 操作板は写さない
        self.assertTrue(win.action_box.isVisible())                      # 撮った後は元どおり
        self.assertIn(day, chart.info.text())
        self.assertFalse(chart.panes[-1].date_axis.hidden)
        self.assertIn("## 今の建玉\n- 買い 100株", dialog.text.toPlainText())
        self.assertFalse(self.folder.exists())                           # 開いただけでは保存しない

        url = Path(dialog.shot.mime().urls()[0].toLocalFile())           # ドラッグで渡すファイル
        self.assertTrue(url.name.startswith("チャート 撮影"))
        self.assertFalse(QtGui.QPixmap(str(url)).isNull())
        self.assertEqual(dialog.save(), url)
        self.assertEqual(len(list(self.folder.iterdir())), 1)
        dialog.copy_image()
        self.assertEqual(QtWidgets.QApplication.clipboard().pixmap().size(), dialog.shot.image.size())
        dialog.copy_text()
        self.assertEqual(QtWidgets.QApplication.clipboard().text(), dialog.text.toPlainText())

        dialog.hidden.setChecked(False)                                  # 伏せるのをやめると、撮り直す
        self.assertIn(day, seen[-1][0])
        self.assertIn("トヨタ自動車", dialog.text.toPlainText())
        dialog.questions["future"].setChecked(True)
        dialog.questions["situation"].setChecked(False)
        again = self.ask()
        self.assertEqual([k for k, b in again.questions.items() if b.isChecked()], ["future"])  # 前の選び方を覚える


for _name in [n for n in dir(TestPracticeScreen) if n.startswith("test_")]:
    setattr(TestAskScreen, _name, None)
del TestPracticeScreen


if __name__ == "__main__":
    unittest.main()
