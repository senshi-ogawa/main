"""バグチェックで見つかった不具合が、戻ってこないことを確かめる。"""
from __future__ import annotations

import os
import subprocess
import sys
import time
import unittest
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from unittest import mock

import test_practice as tp  # QT_QPA_PLATFORM もここで決まる
from PySide6 import QtCore, QtWidgets

from kabutrainer import drawings as dr
from kabutrainer import jump as jp
from kabutrainer import position as ps
from kabutrainer import practice as pr
from kabutrainer import rules as rl
from kabutrainer.chart_data import ChartData
from kabutrainer.ui import fonts
from kabutrainer.ui.costs_dialog import CostsDialog
from kabutrainer.ui.main_window import MainWindow, tell_unsaved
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


class TestSplit(unittest.TestCase):
    def test_ratio(self):
        for old, new, times in ((2000, 1000, 2), (2000, 400, 5), (1500, 1000, Fraction(3, 2)), (100, 1000, Fraction(1, 10)),
                                (2000, 2000, None), (2000, 1985, None), (2000, 1913.7, None), (2000, 0, None)):
            self.assertEqual(pr.split_ratio(old, new), times, (old, new))

    def changed(self, s, factor, only=None):
        """記録した後に、株価が 1/factor に直された（only があれば、その日だけ）。"""
        closes = {d: c for d, c in s.basis}
        return lambda date: None if date not in closes else \
            pr.Bar(date, 0, 0, 0, closes[date] / (factor if only in (None, date) else 1), 0)

    def test_one_corrected_day_is_not_a_split(self):
        s, b = tp.session(), tp.bars([2000] * 9)
        for _ in range(6):
            s.advance(b, 0, "", pr.Costs())
        self.assertEqual(len(s.basis), pr.BASIS)
        self.assertEqual(s.split_since(self.changed(s, 2)), 2)
        self.assertEqual(s.split_since(self.changed(s, 1.05)), Fraction(21, 20))
        self.assertIsNone(s.split_since(self.changed(s, 1)))
        self.assertIsNone(s.split_since(self.changed(s, 2001 / 1801, s.current)))
        self.assertIsNone(s.split_since(self.changed(s, 2, s.current)))

    def test_old_record_with_reserves_only(self):
        s, b = tp.session(cash=5_000_000), tp.bars([2000] * 9)
        s.place(300, pr.LIMIT, 1999, "open", pr.Costs())
        s.advance(b, 0, "", pr.Costs())
        s.basis = []
        half = {x.date.isoformat(): pr.Bar(x.date, x.open / 2, x.high / 2, x.low / 2, x.close / 2, 1) for x in b}
        self.assertEqual(s.split_since(half.get), 2)
        self.assertIsNone(s.split_since({x.date.isoformat(): x for x in b}.get))

    def test_record_of_the_version_before(self):
        data = {**tp.session().to_dict(), "basis": ["2026-01-05", 2000.0], "version": 5}
        self.assertEqual(pr.Session.from_dict(data).basis, [["2026-01-05", 2000.0]])

    def test_money_does_not_change(self):
        s, b, costs = tp.session(cash=5_000_000), tp.bars([2000, 2000, 2000, 2100, 2200, 2200]), pr.Costs()
        s.advance(b, 300, "", costs, mode="open")
        s.advance(b, -100, "", costs, mode="open", credit=True)
        s.place(-300, pr.STOP, 1800, "close", costs)
        before, profit = s.account(costs), s.profit(2000, 1.0, costs)
        half = tp.bars([1000, 1000, 1000, 1050, 1100, 1100])
        at = {x.date.isoformat(): x for x in half}.get
        self.assertEqual(s.split_since(at), 2)
        s.split(s.split_since(at))
        after = s.account(costs)
        self.assertEqual([lot[1] for lot in after.lots], [lot[1] * 2 for lot in before.lots])
        self.assertAlmostEqual(after.cash, before.cash)
        self.assertAlmostEqual(s.profit(1000, 1.0, costs), profit)
        self.assertEqual((s.reserves[0].order, s.reserves[0].price), (-600, 900))
        s.advance(half, 0, "", costs)
        self.assertFalse(s.reserves[0].fill_date)            # 分割しただけでは、逆指値は約定しない


class TestBadRules(unittest.TestCase):
    def test_bad_numbers_are_refused(self):
        good = rl.Rulebook(rules=[rl.Rule("no_buy", "close", 0, "gt", "sma", 25)]).to_dict()
        self.assertEqual(len(rl.Rulebook.from_dict(good).rules), 1)
        for bad in (float("nan"), float("inf"), "25", None):
            with self.assertRaises(ValueError):
                rl.Rulebook.from_dict({**good, "rules": [{**good["rules"][0], "right_n": bad}]})
            steps = [dict(x) for x in good["methods"][0]["steps"]]
            steps[1] = {**steps[1], "signal": {**steps[1]["signal"], "right_n": bad}}
            with self.assertRaises(ValueError):
                rl.Rulebook.from_dict({**good, "methods": [{**good["methods"][0], "steps": steps}]})
        steps = [{k: v for k, v in x.items() if k != "signal"} for x in good["methods"][0]["steps"]]
        book = rl.Rulebook.from_dict({**good, "methods": [{**good["methods"][0], "steps": steps}]})
        self.assertIsNone(book.methods[0].steps[1].signal)   # 合図がなければ、自分で判断する段階とみなす


class TestOnlyOne(unittest.TestCase):
    def test_second_window_does_not_open(self):
        code = """
import sys
from pathlib import Path
from unittest import mock
from PySide6 import QtCore, QtWidgets
from kabutrainer.ui import main_window as mw
app = QtWidgets.QApplication([])
lock = QtCore.QLockFile(str(Path(sys.argv[1]) / "app.lock"))
assert lock.tryLock(0)
with mock.patch.object(mw, "MainWindow", side_effect=AssertionError), \\
        mock.patch.object(QtWidgets.QMessageBox, "information") as told:
    assert mw.run(Path(sys.argv[1]) / "p.sqlite3") == 0
assert "すでに開いています" in told.call_args[0][2]
lock.unlock()
(Path(sys.argv[1]) / "app.lock").write_text("")     # 中身のない鍵が残っていても、開ける
with mock.patch.object(mw, "MainWindow", side_effect=KeyError("開いた")):
    try:
        mw.run(Path(sys.argv[1]) / "p.sqlite3")
    except KeyError:
        pass
    else:
        raise AssertionError("開けない")
"""
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            done = subprocess.run([sys.executable, "-X", "utf8", "-c", code, folder], capture_output=True,
                                  cwd=Path(__file__).parents[1], env={**os.environ, "QT_QPA_PLATFORM": "offscreen"})
        self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))


class TestScreen(tp.TestPracticeScreen):
    def test_split_while_practicing(self):
        self.start()
        practice = self.win.practice
        practice.set_order(1, 300, "open")
        practice.next_day()
        practice.place_reserve(-1, pr.STOP, practice.latest_price()[0] * 0.5, 300, "close")
        profit = practice.session.profit(*practice.latest_price(), practice.costs)
        store = practice.store
        store.write_bars("7203.T", [type(b)(b.date, b.open / 2, b.high / 2, b.low / 2, b.close / 2, b.volume * 2)
                                    for b in store.bars("7203.T")], replace_all=True)
        self.win.reload()
        self.assertIn("2倍", self.warnings[-1])
        self.assertEqual(practice.holdings(1)[0][1], 600)
        self.assertAlmostEqual(practice.session.profit(*practice.latest_price(), practice.costs), profit)
        count = len(self.warnings)
        self.win.reload()                                       # 2度は直さない
        self.assertEqual((practice.holdings(1)[0][1], len(self.warnings)), (600, count))
        self.assertEqual(len(list(practice.files.folder.glob("*.before-split"))), 1)
        practice.next_day()
        self.assertTrue(practice.session.reserves[0].waiting)

    def test_practice_without_prices_is_not_opened(self):
        self.start()
        practice = self.win.practice
        practice.next_day()
        kept = practice.session
        for symbol, interval in (("9999.T", "1d"), ("7203.T", "1h")):
            lost = replace(kept, id="lost" + symbol[:4], symbol=symbol, interval=interval)
            practice.files.save(lost)
            practice._open(lost)
            self.assertIn("データがありません", self.warnings[-1])
            self.assertIs(practice.session, kept)
            practice.files.set_current(lost)
            other = MainWindow(self.db)                          # 前は、ここで落ちて起動できなくなった
            self.assertIsNone(other.practice.session)
            other.close()

    def test_old_file_does_not_take_back_the_list(self):
        self.start()
        files, practice, path = self.win.documents, self.win.practice, self.db.parent / "a.kabu"
        practice.next_day()
        files.save(path)
        files.open(path)
        self.assertEqual(len(practice.files.load_all()), 1)      # 同じ内容なら増えない
        for _ in range(5):
            practice.next_day()
        files.open(path)
        self.assertEqual(len(practice.session.days), 1)
        self.assertEqual(sorted(len(s.days) for s in practice.files.load_all()), [1, 6])
        self.assertIn("別の練習として", self.win.status.text())
        files.open(path)
        self.assertEqual(len(practice.files.load_all()), 2)      # 開き直しても増えない
        for _ in range(2):
            practice.next_day()
        files.save(path)
        files.open(path)
        self.assertEqual(len(practice.files.load_all()), 2)

    def test_undo_after_the_next_day(self):
        self.start()
        chart, practice = self.win.chart, self.win.practice
        chart.shapes = [dr.Shape(dr.HLINE, [(chart.data.dates[5], 120.0)])]
        chart._changed()
        chart.shapes = []
        chart._changed()
        practice.next_day()
        self.assertTrue(chart.undo_shapes())
        self.assertEqual(len(chart.shapes), 1)
        practice.next_day()
        self.assertEqual(len(chart.shapes), 1)
        self.win.documents.new()
        self.assertFalse(chart.undo_shapes())                    # 別の練習には持ち越さない

    def test_escape_while_dragging_a_shape_puts_it_back(self):
        self.start()
        chart = self.win.chart
        chart.shapes = [dr.Shape(dr.HLINE, [(chart.data.dates[5], 120.0)])]
        chart._changed()
        chart._select(chart.shapes[0])
        a, b = QtCore.QPointF(5, 120), QtCore.QPointF(5, 150)
        chart._sweeping = True
        chart._drag = chart.shapes[0], None, chart.shapes[0].positions(chart.data.dates)
        chart._swept(True, a, b, False, False)
        self.assertEqual(chart.shapes[0].points[0][1], 150)
        chart.release()
        self.assertEqual(chart.shapes[0].points[0][1], 120)
        chart._swept(True, a, b, False, True)
        self.assertEqual(chart.shapes[0].points[0][1], 120)
        self.assertIsNone(chart.selection)
        chart.undo_shapes()
        self.assertEqual(chart.shapes, [])

    def test_export_in_yen_while_practicing(self):
        s, b = tp.session(), tp.bars([1.10, 1.10, 1.12, 1.12])
        s.symbol, s.kind, s.unit = "EURUSD=X", "fx", 1000
        costs, rate = pr.Costs(spreads={}), lambda d, opening=False: 150.0
        s.advance(b, 1000, "", costs, rate)
        s.advance(b, 0, "", costs, rate)
        text = pr.export_text(s, b, costs, rate_of=rate)
        self.assertIn("最終の損益: +153,000円", text)   # 1,000通貨 × (2.12 - 1.10) × 150円

    def halve(self):
        store = self.win.practice.store
        store.write_bars("7203.T", [type(b)(b.date, b.open / 2, b.high / 2, b.low / 2, b.close / 2, b.volume * 2)
                                    for b in store.bars("7203.T")], replace_all=True)

    def test_split_found_before_moving(self):
        for move in ("next_day", "previous_day", "jump", "run"):
            with self.subTest(move):
                self.start()
                practice = self.win.practice
                practice.set_order(1, 300, "open")
                practice.next_day()
                profit = practice.session.profit(*practice.latest_price(), practice.costs)
                self.halve()                                    # 更新の途中で、画面はまだ読み直していない
                if move in ("next_day", "previous_day"):
                    getattr(practice, move)()
                    self.assertIn("2倍", self.warnings[-1])
                else:
                    with self.assertRaisesRegex(ValueError, "2倍"):
                        practice.jump(practice.bars(practice.session, False)[-2].date) if move == "jump" \
                            else practice.run_until(jp.Conditions(most=2))
                self.assertEqual((len(practice.session.days), practice.holdings(1)[0][1]), (1, 600))
                self.assertAlmostEqual(practice.session.profit(*practice.latest_price(), practice.costs), profit)
                practice.close_session()

    def test_old_file_after_a_split_does_not_pile_up(self):
        self.start()
        files, practice, path = self.win.documents, self.win.practice, self.db.parent / "a.kabu"
        practice.set_order(1, 300, "open")
        practice.next_day()
        files.save(path)
        self.halve()
        for _ in range(3):
            files.open(path)
            self.assertEqual(practice.holdings(1)[0][1], 600)
        self.assertEqual(len(practice.files.load_all()), 1)

    def test_deposit_after_going_back_is_not_lost(self):
        self.start()
        files, practice, path = self.win.documents, self.win.practice, self.db.parent / "a.kabu"
        practice.next_day()
        practice.next_day()
        files.save(path)
        practice.previous_day()
        practice.deposit(500_000)
        files.open(path)
        self.assertEqual(sorted(len(s.deposits) for s in practice.files.load_all()), [1, 2])

    def test_short_of_money_is_told_after_many_days(self):
        for move in ("jump", "run"):
            with self.subTest(move):
                self.start()
                practice = self.win.practice
                practice.set_order(1, 1_000_000, "open")
                with mock.patch.object(practice, "_warn_near_order") as near:
                    if move == "jump":
                        practice.jump(practice.bars(practice.session, False)[-2].date)
                    else:
                        practice.run_until(jp.Conditions(most=3))
                self.assertIn("資金が足りず", near.call_args[0][0])
                practice.close_session()

    def test_two_notes_in_one_balloon(self):
        with mock.patch.object(self.win.practice, "_warn_near_order") as near:
            self.win.practice._tell([("あ（い）", "1"), ("う", "2")])
        near.assert_called_once()
        self.assertEqual(near.call_args[0][0], "あ、う")
        self.assertIn("<b>う</b><br>2", near.call_args[0][1])

    def test_escape_while_choosing_a_range(self):
        self.start()
        chart = self.win.chart
        a, b = QtCore.QPointF(5, 120), QtCore.QPointF(15, 150)
        for tool in ("", dr.LINE):
            chart.set_tool(tool)
            chart._swept(True, a, b, True, False)
            chart.release()
            chart._swept(True, a, b, False, False)
            chart._swept(True, a, b, False, True)
            self.assertEqual((chart.selection, chart.shapes, chart.draft), (None, [], None))
        chart._swept(True, a, b, True, True)
        self.assertIsNotNone(chart.selection)                    # 次のドラッグは、ふつうに使える

    def test_unsaved_change_is_told(self):
        with mock.patch.object(QtWidgets.QMessageBox, "warning") as told:
            hook = tell_unsaved(self.win, lambda *a: None)
            hook(ValueError, ValueError("x"), None)
            told.assert_not_called()
            hook(PermissionError, PermissionError("だめ"), None)
            hook(PermissionError, PermissionError("だめ"), None)
        told.assert_called_once()

    def test_failed_save_is_told_once_and_practice_goes_on(self):
        self.start()
        practice = self.win.practice
        with mock.patch.object(practice.files, "save", side_effect=PermissionError("だめ")):
            practice.next_day()
            practice.next_day()
        told = [x for x in self.warnings if "保存できませんでした" in x]
        self.assertEqual((len(told), len(practice.session.days)), (1, 2))
        self.assertEqual(self.win.chart.data.dates[-1], practice.session.current_date)
        practice.next_day()
        self.assertEqual(len(practice.files.load_all()[0].days), 3)

    def test_margin_call_after_moving_many_days(self):
        for move in ("jump", "run"):
            with self.subTest(move):
                self.start()
                practice = self.win.practice
                practice.costs.margin_keep = 10 ** 6            # 建玉があれば、必ず下回る
                practice.set_order(-1, 100, "open", credit=True)
                practice.next_day()
                with mock.patch.object(practice, "_warn_near_order") as near:
                    if move == "jump":
                        practice.jump(practice.bars(practice.session, False)[-2].date)
                    else:
                        practice.run_until(jp.Conditions(most=3))
                self.assertIn("追証", near.call_args[0][0])
                practice.close_session()

    def test_buttons_stay_inside_with_big_letters(self):
        self.start()
        practice, box = self.win.practice, self.win.action_box
        practice.set_order(1, 300, "open")
        practice.next_day()
        self.win.show()
        for scale, size in ((2.0, (900, 710)), (2.0, (1280, 745)), (1.8, (1366, 728)), (1.4, (900, 710)), (1.0, (1280, 800))):
            self.win.set_font_scale(scale)
            self.win.resize(*size)
            for _ in range(3):
                self.app.processEvents()
            for button in (*box.buttons.values(), box.reserve, box.run, box.cancel, box.finish):
                bottom = button.mapTo(self.win.chart, QtCore.QPoint(0, button.height())).y()
                self.assertLessEqual(bottom, self.win.chart.height(), (scale, button.text()))
            self.assertLessEqual(box.width(), self.win.chart.width(), scale)
        for room in (150, 186, 400, 800):                            # Windows のいちばん小さい窓では、186 しか残らない
            with mock.patch.object(self.win.chart, "height", return_value=room):
                box.fit()
            self.assertLessEqual(box.finish.geometry().bottom(), room)
        self.assertFalse(box.compact)                           # 場所があれば、元の大きさに戻る
        self.win.set_font_scale(1.0)

    def test_hundreds_of_lots_stay_quick(self):
        held = self.win.action_box.held
        held.show_lots([(1, f"2025-01-{n % 28 + 1:02}", 100, "1,000", 5, "現物買い") for n in range(400)], "株")
        began = time.perf_counter()
        for _ in range(8):
            held.fit(300, 200)
        self.assertLess(time.perf_counter() - began, 2.0)       # 直す前は10秒以上
        self.assertIn("400件", held.label.text())

    def test_huge_outlook_days_do_not_stop_the_start(self):
        self.win.settings.setValue("outlook_days", "999999999999999999999")
        self.win.settings.sync()
        other = MainWindow(self.db)
        self.assertEqual(other.practice.panel.outlook_days.currentData(), 20)
        other.close()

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
