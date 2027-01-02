"""予想の手法のデータベースのテスト。"""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
from test_practice import TestPracticeScreen, bars

from PySide6 import QtCore, QtWidgets

from kabutrainer import formula as fm
from kabutrainer import technique as tq
from kabutrainer.chart_data import ChartData
from kabutrainer.ui.technique_dialog import AddDialog, TechniqueDialog

SIMPLE = {"name": "三日の高値", "category": "節目の価格", "summary": "三日の高値を見る",
          "lines": [{"label": "三日高値", "price": "highest(high, 3)"}]}


def data(prices):
    return ChartData.from_bars(bars(prices))


def walk(count, seed=5):
    return list(1000 + np.cumsum(np.random.default_rng(seed).normal(0, 8, count)).round())


class TestFormula(unittest.TestCase):
    def value(self, text, prices=tuple(range(100, 200))):
        return fm.evaluate(text, fm.Market(data(list(prices))))

    def test_values(self):
        # bars(o) は 始 o、高 o+2、安 o-2、終 o+1
        for text, want in (("close", 200), ("close - 2 * 3", 194), ("ago(close, 2)", 198), ("highest(high, 3)", 201),
                           ("lowest(low, 3)", 195), ("avg(close, 3)", 199), ("1 if close > open else 0", 1),
                           ("none if close > open else 1", None), ("not (close > 500)", 1), ("close / 0", None),
                           ("close > 1 and none > 1", 0), ("avg(close, 101)", None), ("round_above(1)", 250),
                           ("round_below(1)", 150), ("round_below(2)", 100), ("min(3, 2) + abs(-1) + sqrt(4)", 5),
                           ("stall_high()", None), ("close - -1", 201)):
            got = self.value(text)
            self.assertTrue(got != got if want is None else got == want, f"{text} = {got}")

    def test_weeks_and_months(self):
        d = data(range(100, 200))
        week = [i for i, x in enumerate(d.dates) if x.isocalendar()[:2] == d.dates[-8].isocalendar()[:2]]
        m = fm.Market(d)
        self.assertEqual(fm.evaluate("month_low(0)", m),
                         min(v for v, x in zip(d.low, d.dates) if (x.year, x.month) == (d.dates[-1].year, d.dates[-1].month)))
        self.assertIn(fm.evaluate("week_high(1)", m), (d.high[week[-1]], d.high[week[-1] + 1], *d.high[-8:]))
        self.assertTrue(np.isnan(fm.evaluate("month_high(99)", m)))

    def test_only_known_words_run(self):
        for bad in ("__import__('os').system('ls')", "open('x')", "close.__class__", "[1, 2]", "close[0]", "lambda: 1",
                    "'a' * 99", "2 ** 99", "foo", "foo(1)", "avg(close)", "avg(close + 1, 3)", "avg(close, 0)",
                    "avg(close, 2.5)", "avg(close, 99999)", "avg(close, n=3)", "True", "", "close +", "(" * 300, "1+" * 250 + "1"):
            with self.assertRaises(fm.FormulaError, msg=bad):
                fm.parse(bad)

    def test_nothing_looks_ahead(self):
        """後の株価を足しても、どの関数の値も変わらない。"""
        prices = walk(420)
        whole = fm.Market(data(prices))
        texts = sorted({x[k] for t in tq.BUILT_IN for x in (*t.lines, *t.ranges) for k in ("price", "low", "high") if k in x})
        texts += ["week_high(1)", "month_close(1)", "volume_node(60, 1)", "gap_above(1)", "gap_below(1)", "ema(close, 10)", "rsi(14)"]
        seen = 0
        for i in (80, 299, 340, 390):
            part = fm.Market(data(prices[:i + 1]))
            for text in texts:
                a, b = fm.evaluate(text, part), fm.evaluate(text, whole, i)
                np.testing.assert_allclose(a, b, err_msg=f"{text} {i}")
                seen += a == a
        self.assertGreater(seen, 100)


class TestTechnique(unittest.TestCase):
    def test_every_built_in_method_gives_something_somewhere(self):
        names = [t.name for t in tq.BUILT_IN]
        self.assertEqual(len(set(names)), len(names))
        self.assertTrue(set(tq.DEFAULT) <= {t.id for t in tq.BUILT_IN})
        quiet = set(names)
        for seed in range(6):
            for n in (300, 330, 360, 400):
                quiet &= set(tq.run(tq.BUILT_IN, data(walk(n, seed)), 1, track=False).silent)
        self.assertEqual(quiet, set())

    def test_past_hits(self):
        always = tq.Technique.from_dict({**SIMPLE, "ranges": [{"label": "広い", "low": "close - 99", "high": "close + 99", "days": 5},
                                                              {"label": "外れ", "low": "close - 9", "high": "close", "days": 5}]})
        r = tq.run([always], data(range(1000, 1200)), 1)
        self.assertEqual([(x.label, x.hits == x.tries, x.hits) for x in r.ranges][1][:2], ("広い", True))
        self.assertEqual(r.ranges[0].hits, 0)                                 # 上げ続けるので、下の範囲には入らない
        self.assertLessEqual(r.ranges[0].tries, tq.SAMPLES)
        self.assertIn("過去1年で同じ計算をすると", tq.to_html(r, data(range(1000, 1200)), 1))
        few = tq.run([always], data(range(1000, 1010)), 1)
        self.assertIn("当たった割合は出せません", tq.to_html(few, data(range(1000, 1010)), 1))

    def test_texts_and_escape(self):
        t = tq.Technique.from_dict({"name": "<b>x", "summary": "s", "advice": [
            {"when": "close > 1", "text": "値は{close}、割合は{close / open - 1:%}<img src=x>"}, {"text": "いつも"},
            {"when": "close < 1", "text": "出ない"}, {"text": "{none}は出ない"}]})
        d = data([99, 100])
        r = tq.run([t], d, 1)
        self.assertEqual([w for _n, w in r.advice], ["値は101.0、割合は1.0%<img src=x>", "いつも"])
        for html in (tq.to_html(r, d, 1), tq.describe(t)):
            self.assertNotIn("<img", html)
            self.assertNotIn("<b>x", html)

    def test_near_lines_are_gathered(self):
        lines = [tq.Line(110, "a", "A"), tq.Line(109.5, "b", "B"), tq.Line(100, "c", "A")]
        self.assertEqual(tq.gathered(lines, 1), [(109.75, "a、b", 2, 2), (100, "c", 1, 2)])

    def test_levels(self):
        lines = [tq.Line(120, "長い", "A", 1), tq.Line(110, "a", "A", 3), tq.Line(109.5, "b", "B", 3),
                 tq.Line(100, "短い", "A", 3), tq.Line(90, "普通", "C", 2), tq.Line(89.8, "普通2", "D", 2),
                 tq.Line(80, "x", "A", 2), tq.Line(80, "y", "B", 3), tq.Line(80, "z", "C", 3)]
        self.assertEqual([(p, lv) for p, _n, _c, lv in tq.gathered(lines, 1)],
                         [(120, 1), (109.75, 2), (100, 3), (89.9, 2), (80, 1)])  # 2つで参考→普通、3つで1つ上
        self.assertEqual([p for p, *_ in tq.gathered(lines, 1, [1])], [120, 80])
        self.assertEqual(tq.gathered(lines, 1, []), [])
        t = tq.Technique.from_dict({"name": "x", "summary": "s", "lines": [
            {"label": "a", "price": "close", "level": 1}, {"label": "b", "price": "open"}]})
        self.assertEqual([x["level"] for x in t.lines], [1, 2])
        for wrong in (0, 4, "1", 1.5):
            with self.assertRaises(tq.FormulaError):
                tq.Technique.from_dict({"name": "x", "summary": "s", "lines": [{"label": "a", "price": "close", "level": wrong}]})
        self.assertTrue(all(x["level"] in tq.LEVELS for t in tq.BUILT_IN for x in t.lines))
        self.assertIn('"level"', tq.request(""))
        d = data([100 + i % 7 for i in range(300)])
        r = tq.run(tq.BUILT_IN, d, 1, track=False)
        every = tq.to_html(r, d, 1)
        some = tq.to_html(r, d, 1, [1])
        self.assertIn("◎重要", every)
        self.assertNotIn("・参考", some)
        self.assertIn("隠している重要度の節目", some)

    def test_reading_answers(self):
        one = json.dumps(SIMPLE, ensure_ascii=False)
        other = json.dumps({**SIMPLE, "name": "別"}, ensure_ascii=False)
        for text, count in ((one, 1), (f"[{one}, {other}]", 2), (f"できました。\n```json\n{one}\n```\n使い方は…", 1),
                            (f"```json\n{one}\n```\n次\n```json\n{other}\n```", 2), (f"答えは {one} です", 1),
                            (f'{{"techniques": [{one}]}}', 1)):
            self.assertEqual(len(tq.read(text)), count, text)
        for bad, words in (("こんにちは", "JSON"), ("[]", "1つも"), ("{}", "name"), ('{"name": "x"}', "summary"),
                           ('{"name": "x", "summary": "y"}', "どれか"), (one.replace("highest(high, 3)", "magic(3)"), "magic"),
                           (one.replace('"highest(high, 3)"', "[1]"), "式"), ("[1]", "{ }")):
            with self.assertRaises(fm.FormulaError) as e:
                tq.read(bad)
            self.assertIn(words, str(e.exception))
        self.assertEqual(len(tq.read(tq.EXAMPLE)), 1)                         # 依頼文の例はそのまま読める
        asked = tq.request("三尊の説明")
        self.assertIn("三尊の説明", asked)
        for name in fm.FUNCTIONS:
            self.assertIn(name, asked)

    def test_library_keeps_and_saves(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "t.json"
            lib = tq.Library(path)
            self.assertEqual([t.id for t in lib.active()], list(tq.DEFAULT))
            new = tq.Technique.from_dict(SIMPLE)
            lib.add([new])
            lib.choose("levels", False)
            again = tq.Library(path)
            self.assertEqual(again.to_dict(), lib.to_dict())
            self.assertEqual([t.id for t in again.active()], ["history", new.id])
            again.add([tq.Technique.from_dict({**SIMPLE, "summary": "新しい"})])
            self.assertEqual([t.summary for t in again.own.values()], ["新しい"])
            self.assertEqual(again.merge({"techniques": [SIMPLE, {**SIMPLE, "name": "別"}]}), 1)
            self.assertEqual(again.own[new.id].summary, "新しい")
            again.remove(new.id)
            self.assertEqual(list(tq.Library(path).own), ["own:別"])
            path.write_text("壊れた", encoding="utf-8")
            broken = tq.Library(path)
            broken.add([new])
            self.assertEqual(path.with_suffix(".broken.json").read_text(encoding="utf-8"), "壊れた")
            self.assertIn(new.id, tq.Library(path).own)


class TestTechniqueScreen(TestPracticeScreen):
    def test_hide_levels(self):
        self.start()
        p, chart = self.win.practice, self.win.chart
        p.library.choose("extremes", True)
        p.show_forecast()
        every = {x[3] for x in chart.advice_lines}
        self.assertIn(3, every)
        p.panel.levels[3].setChecked(False)                  # 参考の節目を隠す
        self.assertNotIn(3, {x[3] for x in chart.advice_lines})
        self.assertIn("隠している重要度の節目", p.panel.forecast.text())
        self.win.close()
        self.open()                                           # 次に開いても隠したまま
        p = self.win.practice
        self.assertFalse(p.panel.levels[3].isChecked())
        self.assertEqual(p.levels, {1, 2})
        for box in p.panel.levels.values():
            box.setChecked(False)
        self.assertEqual(self.win.chart.advice_lines, [])
        self.win.close()
        self.open()
        self.assertEqual(self.win.practice.levels, set())

    def test_zigzag_technique_draws_zigzag(self):
        self.start()
        p, chart = self.win.practice, self.win.chart
        self.win.set_indicators([i for i in chart.indicators if i.key != "zigzag"])
        p.show_forecast()
        self.assertFalse(chart.advice_zigzag)
        before = len(chart.advice_items)
        p.library.choose("zigzag", True)
        p.show_forecast()
        self.assertTrue(chart.advice_zigzag)
        self.assertGreater(len(chart.advice_items), before)
        p.set_show_advice(False)
        self.assertFalse(chart.advice_zigzag)

    def test_choose_show_and_hide(self):
        self.start()
        p, chart = self.win.practice, self.win.chart
        text = p.panel.forecast.text
        self.assertIn("予想レンジ", text())
        self.assertEqual(len(chart.advice_ranges), 2)
        dialog = TechniqueDialog(p.library, lambda t: "", self.win)
        dialog.changed.connect(p.show_forecast)
        dialog.clear()
        self.assertEqual((chart.advice_items, chart.advice_ranges), ([], []))
        self.assertIn("選ばれていません", text())
        x1 = chart.price.viewRange()[0][1]
        self.assertAlmostEqual(x1, 100 - 0.5 + 3, delta=0.1)                  # レンジがなければ、右の余白は元のまま
        dialog.add([tq.Technique.from_dict(SIMPLE)])
        self.assertEqual(dialog.current.name, "三日の高値")
        self.assertIn("三日高値", text())
        self.assertEqual([x[0] for x in chart.advice_lines], [201])
        item = dialog.tree.findItems("きりのよい価格", QtCore.Qt.MatchFlag.MatchContains | QtCore.Qt.MatchFlag.MatchRecursive)[0]
        item.setCheckState(0, QtCore.Qt.CheckState.Checked)
        self.assertIn("きりのよい価格（上）", text())
        before = len(chart.advice_lines)
        p.toggle_advice()
        self.assertEqual(chart.advice_items, [])
        self.assertIn("隠しています", text())
        p.next_day()
        self.assertEqual(chart.advice_items, [])
        p.toggle_advice()
        self.assertEqual(len(chart.advice_lines), before)
        self.assertEqual([x[0] for x in chart.advice_lines if "三日高値" in x[1]], [202])   # 次の日の値に変わる
        tops = [dialog.tree.topLevelItem(i).text(0) for i in range(dialog.tree.topLevelItemCount())]
        self.assertEqual(tops, ["自分で登録した手法（1件）", f"アプリに入っている手法（{len(tq.BUILT_IN)}件）"])
        own = dialog.tree.topLevelItem(0).child(0).child(0)
        self.assertEqual(own.data(0, QtCore.Qt.ItemDataRole.UserRole).name, "三日の高値")   # 自分の手法は内蔵と分かれる
        dialog.search.setText("三日")
        self.assertEqual(dialog.tree.topLevelItemCount(), 1)
        self.assertTrue(dialog.delete.isEnabled())
        dialog.remove(dialog.current)
        self.assertNotIn("三日高値", text())
        dialog.search.clear()
        self.assertIn("まだありません", dialog.tree.topLevelItem(0).child(0).text(0))   # 空でも自分の欄は出す
        self.assertFalse(dialog.delete.isEnabled())                           # 最初からある手法は消せない
        self.assertTrue(json.loads(dialog.edit_text())["name"].endswith("（自分用）"))

    def test_loading(self):
        self.start()
        p = self.win.practice
        add = AddDialog(p.library, lambda t: tq.check(t, self.win.chart.data, 1))
        self.assertFalse(add.add.isEnabled())
        add.material.setPlainText("酒田五法")
        add.copy_request()
        self.assertIn("酒田五法", QtWidgets.QApplication.clipboard().text())
        add.answer.setPlainText(json.dumps(SIMPLE).replace("highest", "biggest"))
        self.assertFalse(add.add.isEnabled())
        self.assertIn("biggest", add.state.toPlainText())
        add.copy_error()
        self.assertIn("biggest", QtWidgets.QApplication.clipboard().text())
        folder = Path(self.tmp.name)
        (folder / "a.json").write_text(json.dumps(SIMPLE), encoding="utf-8")
        (folder / "b.txt").write_text("```json\n" + tq.EXAMPLE + "\n```", encoding="utf-8")
        (folder / "c.txt").write_text("違う", encoding="utf-8")
        add.read_files([folder / "a.json", folder / "b.txt", folder / "c.txt"])
        self.assertEqual(len(add.found), 2)
        self.assertEqual(add.add.text(), "2件を登録する")
        self.assertIn("c.txt", add.state.toPlainText())
        self.assertIn("三日高値 201.0", add.state.toPlainText())

    def test_moves_with_the_backup(self):
        self.start()
        p = self.win.practice
        p.library.add([tq.Technique.from_dict(SIMPLE)])
        path = Path(self.tmp.name) / "all.json"
        p._save_path = lambda *_: path
        p.export_all()
        p.library.remove("own:三日の高値")
        p.import_records(path, lambda s: False)
        self.assertIn("own:三日の高値", p.library.own)


for _name in [n for n in dir(TestPracticeScreen) if n.startswith("test_")]:
    setattr(TestTechniqueScreen, _name, None)
del TestPracticeScreen


if __name__ == "__main__":
    unittest.main()
