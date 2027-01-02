"""バグチェックで見つかった不具合が、戻ってこないことを確かめる。"""
from __future__ import annotations

import time
import unittest
from unittest import mock

import test_practice as tp  # QT_QPA_PLATFORM もここで決まる
from PySide6 import QtCore, QtWidgets

from kabutrainer import position as ps
from kabutrainer import practice as pr
from kabutrainer import rules as rl
from kabutrainer.chart_data import ChartData
from kabutrainer.ui import fonts
from kabutrainer.ui.costs_dialog import CostsDialog
from kabutrainer.ui.main_window import MainWindow
from kabutrainer.ui.practice_files import SaveDialog
from kabutrainer.ui.rules_dialog import Operand


class TestPreview(unittest.TestCase):
    def test_repay_preview_is_what_really_happens(self):
        for side in (1, -1):
            s, b, costs = tp.session(), tp.bars([200] * 12), pr.Costs()
            s.advance(b, 200 * side, "", costs, mode="open", credit=True)
            for _ in range(4):
                s.advance(b, 0, "", costs)
            seen = ps.preview(s, -100 * side, "close", None, 200, 1.0, costs, credit=True)
            self.assertEqual(len(s.days), 5)                       # 記録は変えない
            s.advance(b, -100 * side, "", costs, mode="close", credit=True)
            real = ps.read(s, 200, 1.0, costs)
            self.assertAlmostEqual(seen.profit, real.profit, delta=5)      # 祝日の分の金利だけ違いうる
            self.assertAlmostEqual(seen.break_even, real.break_even, delta=0.1)

    def test_next_fill_skips_the_weekend(self):
        s = tp.session()
        for now, then in (("2026-01-09", "2026-01-12"), ("2026-01-08", "2026-01-09"),
                          ("2026-01-09T10:00:00", "2026-01-09T11:00:00"), ("2026-01-09T15:00:00", "2026-01-12T15:00:00")):
            s.current = now
            self.assertEqual(ps._next_fill(s), then)


class TestLots(unittest.TestCase):
    def both(self):
        s, b, costs = tp.session(), tp.bars([200] * 12), pr.Costs()
        s.place(100, pr.LIMIT, 210, "open", costs, credit=True)      # 次の足で約定する信用買い
        s.advance(b, -100, "", costs, mode="open")                  # 同じ足で約定する信用売り
        lots = s.account(costs).lots
        self.assertEqual(sorted(lot[1] for lot in lots), [-100, 100])
        self.assertEqual(lots[0][0], lots[1][0])
        return s, b, costs, lots[0][0]

    def test_long_and_short_of_the_same_day_can_be_closed(self):
        for order, left in ((100, 100), (-100, -100)):
            s, b, costs, day = self.both()
            s.advance(b, order, "", costs, lots=[[day, 100]], mode="close", credit=True)
            self.assertEqual([lot[1] for lot in s.account(costs).lots], [left])

    def test_too_many_is_still_refused(self):
        s, b, costs, day = self.both()
        for lots in ([[day, 200]], [["2020-01-01", 100]]):
            with self.assertRaises(ValueError):
                s._check_lots(sum(q for _d, q in lots), lots, costs, True)


class TestScreen(tp.TestPracticeScreen):
    def start_again(self):
        self.win.practice._confirm = lambda text: True
        self.win.practice.next_amount = 1_000_000
        self.win.practice.start_at(tp.bars([0] * 60)[-1].date)

    def test_another_practice_does_not_overwrite_the_file(self):
        self.start()
        files, practice = self.win.documents, self.win.practice
        path = self.db.parent / "大事な練習.kabu"
        practice.next_day()
        files.save(path)
        self.assertEqual((files.document, files.name()), (path, "大事な練習"))
        before, first = path.read_bytes(), practice.session.id
        practice.next_day()
        self.assertEqual(files.document, path)                     # 同じ練習の間は、同じファイルに保存する
        self.start_again()
        self.assertIsNone(files.document)
        self.assertNotEqual(files.name(), "大事な練習")
        self.assertNotIn("大事な練習", self.win.windowTitle())
        dialog = SaveDialog("", "大事な練習", path.parent, False, files.document, self.win)
        no = QtWidgets.QMessageBox.StandardButton.No
        with mock.patch.object(QtWidgets.QMessageBox, "question", return_value=no) as asked:
            dialog._save()                                         # 同じ名前を付けたら、上書きしてよいか尋ねる
        asked.assert_called_once()
        self.assertFalse(dialog.result())
        self.assertEqual(path.read_bytes(), before)
        self.assertTrue(files.try_open(path))                      # 開けば、またそのファイルに保存する
        self.assertEqual((files.document, practice.session.id), (path, first))

    def test_closing_or_choosing_from_the_list_detaches_the_file(self):
        self.start()
        files, practice = self.win.documents, self.win.practice
        files.save(self.db.parent / "大事な練習.kabu")
        practice._open(practice.session)
        self.assertIsNotNone(files.document)
        practice._open(None)
        self.assertIsNone(files.document)

    def test_cancelled_reserve_is_in_the_history_at_once(self):
        self.start()
        practice = self.win.practice
        practice.place_reserve(1, pr.LIMIT, 100.0, 100, "open")
        practice.next_day()
        rows = practice.panel.history.topLevelItemCount()
        practice.cancel_reserve(practice.waiting()[0].id)
        self.assertEqual(practice.panel.history.topLevelItemCount(), rows + 1)
        self.assertIn("取り消し", self.win.status.text())

    def test_fee_table_refuses_useless_numbers(self):
        for text in ("1000000,nan", "inf,inf", "1000000,-500", "-1,100", "inf,100"):
            dialog = CostsDialog(pr.Costs(), self.win)
            dialog.table.setPlainText(text)
            with mock.patch.object(QtWidgets.QMessageBox, "warning") as warned:
                dialog._accept()
            warned.assert_called_once()
            self.assertFalse(dialog.result())
        dialog.table.setPlainText("1000000,0\n2000000,500")
        dialog._accept()
        self.assertEqual(dialog.result_costs.tiers, [[1_000_000, 0], [2_000_000, 500]])

    def test_saved_useless_fees_are_dropped(self):
        path = self.db.parent / "costs.json"
        path.write_text('{"tiers": [[1000000, NaN], [Infinity, Infinity], [500, -5], [2000000, 300]], "tax": true}')
        costs = pr.load_costs(path)
        self.assertEqual((costs.tiers, costs.tax), ([[2_000_000, 300]], True))
        CostsDialog(costs, self.win)                                # 設定の画面が開ける

    def test_days_of_a_rule_are_limited(self):
        operand = Operand("wma")
        for typed, kept in ((0, 1), (-5, 1), (999_999_999, rl.MAX_DAYS), (25, 25)):
            operand.number.setValue(typed)
            self.assertEqual(operand.value(), ("wma", kept))
        operand.load("number", -3.5)                                # 数値は今までどおりマイナスも使える
        self.assertEqual(operand.value(), ("number", -3.5))
        data = ChartData.from_bars(tp.bars([100] * 30))
        for key in ("wma", "sma", "ema", "rsi", "bb_upper", "stoch_k"):   # 前に保存した大きな値でも固まらない
            self.assertEqual(len(rl.Series(data).get(key, 999_999_999)), 30)

    def test_marks_in_a_memo_are_shown_as_written(self):
        self.start()
        practice, memo = self.win.practice, "<b>太い</b> & 安い\n次"
        practice.panel.memo.setText(memo)
        practice.next_day()
        row = practice.panel.history.topLevelItem(0)
        self.assertIn("<b>太い</b>", row.text(5))
        self.assertIn("&lt;b&gt;太い", row.toolTip(5))             # 吹き出しは書式つきの文章なので、記号に直す
        self.assertEqual(fonts.tip("25日線 < 75日線"), "25日線 < 75日線")

    def test_long_practice_with_many_orders_stays_quick(self):
        s, costs = tp.session(cash=10 ** 9), pr.Costs()
        b = tp.bars([200 + i % 7 for i in range(1500)])
        for i in range(1400):
            s.advance(b, (100, 0, -100)[i % 3], "", costs)
        began = time.perf_counter()
        ps.read(s, 200, 1.0, costs)
        self.assertLess(time.perf_counter() - began, 1.0)          # 直す前は数秒かかった

    def test_big_letters_do_not_push_the_window_out(self):
        self.start()
        practice = self.win.practice
        practice.set_order(1, 200, "open", None, True)
        practice.next_day()
        try:
            self.win.resize(1360, 860)
            self.win.set_font_scale(2.0)
            for _ in range(5):
                self.app.processEvents()
            self.assertLessEqual(self.win.width(), 1360)
            self.assertLessEqual(self.win.height(), 860)
            label = practice.panel.summary                         # 信用の行が途中で切れない
            self.assertGreaterEqual(label.height(), label.heightForWidth(label.width()))
        finally:
            self.win.set_font_scale(fonts.DEFAULT)

    def test_broken_settings_file_does_not_stop_the_app(self):
        self.win.close()
        QtCore.QSettings(str(self.db.parent / "window.ini"), QtCore.QSettings.Format.IniFormat).sync()
        path = self.db.parent / "window.ini"
        whole = path.read_bytes()
        broken = [whole[:-3], whole[:len(whole) // 2], b"\x00\xff" * 50, b"[General]\nstate=abc\ngeometry=1\n"
                  b"actions=x\ndraw_box=5\nlevel_pos=abc\nfont_scale=zz\noutlook_days=q\n"]
        for data in broken:
            path.write_bytes(data)
            win = MainWindow(self.db)
            win.documents.ask = lambda message, closing: ("discard", None)
            win.show()
            self.app.processEvents()
            self.assertTrue(win.isVisible())
            win.close()


# 画面の土台だけを借りる。練習のテストを二重に走らせない
for _name in [n for n in dir(tp.TestPracticeScreen) if n.startswith("test_")]:
    setattr(TestScreen, _name, None)


if __name__ == "__main__":
    unittest.main()
