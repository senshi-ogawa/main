"""練習のファイル、お気に入り、アイコン、分析の強調のテスト。"""
from __future__ import annotations

import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path

from test_chart import JT, TOYOTA, TestWindow

from PySide6 import QtCore, QtTest, QtWidgets

from kabutrainer import analysis as an
from kabutrainer import drawings as dr
from kabutrainer import practice_file as pf
from kabutrainer.ui import practice_files as ui
from kabutrainer.ui.main_window import MainWindow
from kabutrainer.ui.symbol_list import STAR


class TestPracticeFile(unittest.TestCase):
    def test_names(self):
        self.assertEqual(pf.suggest_name("トヨタ自動車", "2025-08-06"), "トヨタ自動車 2025-08-06")
        self.assertEqual(pf.suggest_name("米ドル/円", "2025-08-06"), "米ドル-円 2025-08-06")
        # 自動の名前なら練習日に合わせて変わり、自分で付けた名前は変えない
        self.assertEqual(pf.suggest_name("トヨタ", "2025-09-01", "トヨタ 2025-08-06"), "トヨタ 2025-09-01")
        self.assertEqual(pf.suggest_name("トヨタ", "2025-09-01", "順張りの練習"), "順張りの練習")

    def test_listing_skips_broken_files_and_backups_are_limited(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            pf.write(folder / "a.kabu", {"session": {"code": "7203", "name": "トヨタ", "current": "2025-08-06"}})
            (folder / "b.kabu").write_text("{壊れた", encoding="utf-8")
            (folder / "c.kabu").write_text('{"sessions": []}', encoding="utf-8")
            self.assertEqual([(i.title, i.day) for i in pf.listing(folder, [str(folder / "なし.kabu")])],
                             [("7203 トヨタ", "2025-08-06")])
            for _ in range(pf.BACKUPS + 3):
                pf.backup(folder / "backups", {})
            self.assertEqual(len(list((folder / "backups").iterdir())), pf.BACKUPS)

    def test_every_icon_can_be_drawn_and_clicked_inside(self):
        for name in dr.ICONS:
            shape = dr.Shape(dr.ICON, [(dt.date(2024, 1, 1), 50)], size=40, text=name, look="both")
            drawn = dr.sketch(shape, [(50, 50)], lambda x, y: (x, y), (100, 100))
            xs, ys = zip(*drawn.area)
            self.assertLessEqual(max(max(xs) - 50, 50 - min(xs), max(ys) - 50, 50 - min(ys)), 20.01, name)
            self.assertGreater(max(max(xs) - min(xs), max(ys) - min(ys)), 30, name)
            self.assertGreater(dr.distance(drawn, 95, 95), 15)
        self.assertEqual(dr.distance(drawn, 45, 42), 0)  # 旗の中


class TestFilesScreen(TestWindow):
    def setUp(self):
        super().setUp()
        self.files = self.win.documents
        self.files.folder = Path(self.tmp.name) / "saves"
        self.path = self.files.folder / "練習.kabu"

    def practise(self):
        """設定を変え、2日進め、図形を描いた状態にする。"""
        self.pick("2914")
        win, practice = self.win, self.win.practice
        practice.start(win.chart.data.dates[200], 5_000_000)
        practice.set_order(1, 100, "open")
        practice.next_day()
        practice.next_day()
        practice.set_order(-1, 100, "close", [[practice.holdings(1)[0][0], 100]])
        practice.panel.memo.setText("利益が出た")
        win.chart.shapes = [dr.Shape(dr.HLINE, [(win.chart.data.dates[150], 101.0)])]
        win.chart._changed()
        win.add_indicator("rsi")
        win.set_shape_style("dash", "dot")
        practice.cycle_memo_mode()
        self.assertEqual(practice.memo_mode, "T")
        win.chart.price.setXRange(120, 180, padding=0)

    def test_everything_comes_back_from_the_file(self):
        self.practise()
        win, practice = self.win, self.win.practice
        win.toggle_favorite(JT)
        session = practice.session.to_dict()
        self.assertTrue(self.files.dirty)
        self.assertEqual(self.files.name(), f"JT {session['current']}".replace("JT", practice.session.name))
        self.files.save(self.path)
        self.assertFalse(self.files.dirty)
        self.assertIn("練習", win.windowTitle())

        self.files.new()
        self.assertEqual((practice.session, win.chart.shapes, self.files.document), (None, [], None))
        self.assertFalse(self.files.dirty)
        win.set_indicators([])
        win.set_shape_style("dash", "solid")
        practice.memo_mode = "全文"
        win.toggle_favorite(JT)
        win.toggle_favorite(TOYOTA)
        self.pick("7203")

        self.assertTrue(self.files.try_open(self.path))
        self.assertEqual(practice.session.to_dict(), session)
        self.assertEqual(win.current, JT)
        self.assertEqual(len(win.chart.shapes), 1)
        self.assertIn("rsi", [i.key for i in win.chart.indicators])
        self.assertEqual((win.chart.style["dash"], practice.memo_mode), ("dot", "T"))
        self.assertEqual((practice.order_side, practice.panel.quantity.value(), practice.order_mode), (-1, 100, "close"))
        self.assertEqual(practice.panel.memo.text(), "利益が出た")
        self.assertAlmostEqual(win.chart.price.viewRange()[0][0], 120, places=3)
        self.assertEqual(win.favorites.symbols, [TOYOTA.symbol, JT.symbol])  # 後から入れたものは消さない
        self.assertFalse(self.files.dirty)
        practice.next_day()                      # 続きから進められる
        self.assertEqual(practice.holdings(1), [])
        self.assertTrue(self.files.dirty)

    def test_bad_file_changes_nothing(self):
        self.practise()
        before = self.files.state()
        warned = []
        self.win.practice.warn = warned.append
        self.files.save(self.path)
        good = json.loads(self.path.read_text(encoding="utf-8"))
        for change in ({"app": "x"}, {"format": 99}, {"costs": {"unknown": 1}}, {"drawings": {}},
                       {"settings": {"indicators": [], "shape_style": {"dash": "wave"}}},
                       {"session": {**good["session"], "symbol": "9999.T"}}):
            self.path.write_text(json.dumps({**good, **change}), encoding="utf-8")
            self.assertFalse(self.files.try_open(self.path), change)
        self.assertEqual(len(warned), 6)
        self.assertEqual(self.files.state(), before)

    def test_close_asks_only_when_something_changed(self):
        win, asked = self.win, []
        answer = ["cancel", None]

        def ask(message, closing):
            asked.append(closing)
            return tuple(answer)

        self.files.ask = ask
        win.file_mode = True
        self.practise()
        win.close()
        self.assertTrue(win.isVisible())       # キャンセルなら閉じない
        answer[:] = ["save", self.path]
        win.close()
        self.assertFalse(win.isVisible())
        self.assertEqual(asked, [True, True])
        again = MainWindow(win.db)
        try:
            self.assertIsNone(again.practice.session)
            self.assertFalse(again.documents.dirty)   # 保存済みなので「前回の続き」は出ない
            self.assertTrue(again.documents.may_leave())
        finally:
            again.close()

    def test_unsaved_state_is_offered_after_a_crash(self):
        self.practise()
        self.win.close()                       # file_mode でないので、何も尋ねずに閉じる
        again = MainWindow(self.win.db)
        try:
            self.assertTrue(again.documents.dirty and again.documents.has_work)
        finally:
            again.close()

    def test_finish_practice_saves_first(self):
        self.practise()
        practice = self.win.practice
        self.files.ask = lambda message, closing: ("cancel", None)
        practice.end_practice()
        self.assertTrue(practice.active)
        self.files.ask = lambda message, closing: ("save", self.path)
        practice.end_practice()
        self.assertEqual((practice.session, self.win.chart.shapes), (None, []))
        self.assertTrue(self.files.try_open(self.path))
        self.assertTrue(practice.active)       # ファイルには終了する前の状態が入っている

    def test_start_choices(self):
        self.practise()
        self.files.save(self.path)
        choices = [self.path]
        self.files.pick = lambda resume: choices.pop(0)
        self.files.start()
        self.assertEqual(self.files.document, self.path)
        choices[:] = [Path(self.tmp.name) / "なし.kabu", "new"]   # 開けなければ、もう一度選ぶ
        self.win.practice.warn = lambda text: None
        self.files.start()
        self.assertEqual((choices, self.win.practice.session), ([], None))

    def test_dialogs(self):
        info = pf.Info(self.path, "2914 JT", "2024-01-05", "2026-01-01 10:00")
        dialog = ui.StartDialog([info], ("2914 JT", "2024/01/05"), self.win)
        self.assertEqual(dialog.list.topLevelItemCount(), 2)
        dialog._open()
        self.assertEqual(dialog.choice, "resume")
        dialog.list.setCurrentItem(dialog.list.topLevelItem(1))
        dialog.open.click()
        self.assertEqual(dialog.choice, self.path)
        dialog.new.click()
        self.assertEqual(dialog.choice, "new")

        save = ui.SaveDialog("保存しますか？", "JT 2024-01-05", self.files.folder, True, None, self.win)
        self.assertEqual(save.path.name, "JT 2024-01-05.kabu")
        save.name.setText("  ")
        self.assertFalse(save.save.isEnabled())
        save.name.setText("a/b.kabu")
        self.assertEqual(save.path, self.files.folder / "a-b.kabu")
        save.save.click()
        self.assertEqual(save.result_choice, ui.SAVE)

    def test_switching_symbols_lets_go_of_the_file(self):
        """開いているファイルは、切り替えた後の状態で上書きされないように手放す。"""
        self.practise()
        self.files.save(self.path)
        asked = []
        self.files.ask_leave = lambda symbol: "pause"
        self.files._settle = lambda message: asked.append(message) or not asked[1:]
        self.win.practice.next_day()                    # 保存していない変更
        self.pick("7203")
        self.app.processEvents()
        self.assertEqual(len(asked), 1)
        self.assertEqual((self.win.current.symbol, self.files.document), (TOYOTA.symbol, None))
        self.files.open(self.path)
        self.assertEqual(self.win.current, JT)
        self.win.practice.next_day()
        self.pick("7203")
        self.app.processEvents()                        # 保存の画面で「キャンセル」
        self.assertEqual((self.win.current, self.files.document), (JT, self.path))
        data = json.loads(self.path.read_text(encoding="utf-8"))
        data["view"]["symbol"] = TOYOTA.symbol          # 前の版で、別の銘柄を表示して保存したファイル
        self.path.write_text(json.dumps(data), encoding="utf-8")
        self.files.open(self.path)
        self.assertEqual(self.win.current, JT)

    def test_favorites(self):
        win = self.win
        self.pick("2914")
        win.search.clear()
        self.app.processEvents()
        row = win.model.items.index(TOYOTA)
        win.list.clicked.emit(win.model.index(row, STAR))
        self.assertEqual(win.model.index(row, STAR).data(), "★")
        win.star.click()
        self.assertEqual(pf.Favorites(win.favorites.path).symbols, [TOYOTA.symbol, JT.symbol])
        self.assertEqual(win.star.text(), "★")
        win.favorites_only.setChecked(True)
        self.assertEqual({s.symbol for s in win.model.items}, set(win.favorites.symbols))
        for symbol in list(win.model.items):
            win.toggle_favorite(symbol)
        self.assertEqual(win.model.items, [])
        win.favorites_only.setChecked(False)
        self.assertGreater(len(win.model.items), 2)

    def test_icon_controls(self):
        self.pick("2914")
        win, chart, box = self.win, self.win.chart, self.win.draw_box
        win.ribbon.setCurrentIndex(2)
        box.tools[dr.ICON].click()
        self.assertTrue(box.rows["icon"].isVisible() and box.rows["look"].isVisible())
        self.assertFalse(box.rows["fill"].isVisible())
        box.icons["★"].click()
        box.size_spin.setValue(60)
        win.set_shape_style("color", "#ff8800")
        view = chart.panes[0].widget
        spot = view.mapFromScene(chart.price.getViewBox().mapViewToScene(QtCore.QPointF(250, 103)))
        QtTest.QTest.mouseClick(view.viewport(), QtCore.Qt.MouseButton.LeftButton, pos=spot)
        star = chart.shapes[0]
        self.assertEqual((star.text, star.size, star.color), ("★", 60, "#ff8800"))
        box.icons["♥"].click()                 # 置いた後でも変えられる
        self.assertEqual(star.text, "♥")
        box.look.setCurrentIndex(box.look.findData("both"))
        self.assertTrue(box.rows["fill"].isVisible() and box.width_spin.isEnabled())
        win.chart.grab()

    def test_analysis_shows_where_it_is(self):
        self.pick("2914")
        chart = self.win.chart
        chart.select_range(100, 160)
        chart.price.setXRange(200, 290, padding=0)
        self.win.analyze_selection()
        dialog = self.win.analysis
        self.assertTrue(dialog.result_data.findings)
        for finding in dialog.result_data.findings:
            self.assertTrue(finding.points or any(finding.lines), finding.name)
            chart.price.setXRange(200, 290, padding=0)
            chart.show_hint(finding.points, finding.lines, finding.name)
            xs = [x for x, _ in finding.points] or [x for line in finding.lines for x, _ in line]
            x0, x1 = chart.price.viewRange()[0]
            self.assertTrue(x0 <= min(xs) and max(xs) <= x1, finding.name)   # 画面の外なら動かして見せる
            self.assertGreaterEqual(len(chart.hints), 4)
        chart.grab()
        dialog.close()
        self.assertEqual(chart.hints, [])


for _name in [n for n in dir(TestWindow) if n.startswith("test_")]:
    if _name not in TestFilesScreen.__dict__:
        setattr(TestFilesScreen, _name, None)
del TestWindow


if __name__ == "__main__":
    unittest.main()
