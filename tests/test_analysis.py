"""選んだ範囲の分析のテスト。形は人工の値動きで確かめる。"""
from __future__ import annotations

import datetime as dt
import unittest

from test_practice import TestPracticeScreen

import numpy as np

from kabutrainer import analysis as an
from kabutrainer.chart_data import ChartData


def chart(closes, opens=None, wick=0.3, volume=None):
    c = np.asarray(closes, dtype=float)
    o = np.asarray(opens, dtype=float) if opens is not None else np.concatenate([[c[0]], c[:-1]])
    dates = [dt.date(2024, 1, 1) + dt.timedelta(days=i) for i in range(len(c))]
    return ChartData(dates, o, np.maximum(o, c) + wick, np.minimum(o, c) - wick, c,
                     np.full(len(c), 1000.0) if volume is None else np.asarray(volume, dtype=float))


def path(*points, step=6):
    """点をまっすぐ結んだ値動き。"""
    out = [points[0]]
    for a, b in zip(points, points[1:]):
        out += list(np.linspace(a, b, step + 1)[1:])
    return out


def names(closes, **kw):
    d = chart(closes, **kw)
    return {f.name: f for f in an.analyze(d, 0, len(d) - 1).findings}


class TestForms(unittest.TestCase):
    def test_double_top_and_bottom(self):
        prices = path(100, 120, 110, 120, 107)
        f = names(prices)["ダブルトップ"]
        self.assertGreaterEqual(f.score, an.MATCH)
        self.assertEqual(f.direction, an.DOWN)
        self.assertIn("割れています", f.check)
        f = names([220 - p for p in prices])["ダブルボトム"]
        self.assertEqual(f.direction, an.UP)
        self.assertIn("超えています", f.check)
        unfinished = names(path(100, 120, 110, 120, 115))["ダブルトップ"]
        self.assertIn("未完成", unfinished.check)

    def test_head_and_shoulders_both_ways(self):
        prices = path(100, 113, 106, 120, 106, 113, 103)
        self.assertGreaterEqual(names(prices)["三尊（ヘッド・アンド・ショルダー）"].score, an.MATCH)
        self.assertEqual(names([220 - p for p in prices])["逆三尊"].direction, an.UP)

    def test_triangles_box_and_channel(self):
        cases = {
            "上昇三角形（アセンディング・トライアングル）": path(100, 120, 105, 120, 110, 120, 115, 119),
            "下降三角形（ディセンディング・トライアングル）": path(120, 100, 115, 100, 110, 100, 105, 101),
            "三角もち合い（シンメトリカル・トライアングル）": path(100, 120, 103, 117, 106, 114, 109, 111),
            "ボックス相場（レンジ）": path(100, 110, 100, 110, 100, 110, 100, 105),
            "上昇チャネル": path(100, 110, 105, 115, 110, 120, 115, 122),
        }
        for name, prices in cases.items():
            self.assertIn(name, names(prices), name)

    def test_saucer_and_trend(self):
        x = np.linspace(-1, 1, 40)
        self.assertIn("ソーサーボトム（なべ底）", names(100 + 20 * x ** 2))
        self.assertEqual(names(np.linspace(100, 130, 40))["上昇トレンド"].direction, an.UP)


class TestIndicatorsAndCandles(unittest.TestCase):
    def test_cross_breakout_and_volume(self):
        prices = [100 - 0.1 * i for i in range(90)] + [91 + 2 * i for i in range(6)]
        volume = [1000] * 95 + [5000]
        d = chart(prices, volume=volume)
        found = {f.name for f in an.analyze(d, 70, 95).findings}
        self.assertTrue({"ゴールデンクロス（5日線と25日線）", "20日高値の更新（ブレイクアウト）",
                         "出来高の急増", "RSIの買われすぎ"} <= found, found)

    def test_candles(self):
        flat = [100 + (i % 2) for i in range(30)]
        d = chart(flat + [98, 103], opens=[100.5] * 30 + [100, 97.5])
        self.assertIn("陽の包み足", {f.name for f in an.analyze(d, 20, 31).findings})
        # 始値と終値が同じデータでは、ローソク足の形を出さない
        d = chart(path(100, 110, 100, 110), opens=path(100, 110, 100, 110))
        result = an.analyze(d, 0, len(d) - 1)
        self.assertFalse([f for f in result.findings if f.category == an.CANDLE])
        self.assertTrue(any("為替" in n for n in result.notes))

    def test_later_prices_are_never_used(self):
        rng = np.random.default_rng(3)
        prices = 100 + np.cumsum(rng.normal(size=300))
        other = np.concatenate([prices[:200], prices[200:] * 5])
        a, b = (an.analyze(chart(p), 120, 199) for p in (prices, other))
        self.assertEqual(a, b)

    def test_short_or_flat_ranges(self):
        d = chart([100, 101, 102, 103])
        self.assertIn("5本以上", an.analyze(d, 0, 3).notes[0])
        self.assertEqual(an.analyze(chart([100] * 30, wick=0), 0, 29).findings, [])

    def test_random_prices_do_not_crash(self):
        rng = np.random.default_rng(0)
        for _ in range(60):
            p = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, 160)))
            first = int(rng.integers(0, 150))
            d = chart(p, wick=0.8)
            last = int(rng.integers(first, 160))
            for f in an.analyze(d, first, last).findings:
                self.assertTrue(an.SHOW <= f.score <= 100)
                self.assertTrue(all(-1 <= i <= last + 1 for i, _ in f.points))


class TestAnalysisScreen(TestPracticeScreen):
    def test_menu_runs_analysis_and_draws_on_the_chart(self):
        self.pick("7203")
        win, chart_view = self.win, self.win.chart
        item = win.chart_menu(150).actions()[2]
        self.assertFalse(item.isEnabled())  # 範囲を選ぶ前
        chart_view.select_range(120, 170)
        item = win.chart_menu(150).actions()[2]
        self.assertEqual(item.text(), "分析（選択中の51本）")
        item.trigger()
        dialog = win.analysis
        self.assertTrue(dialog.isVisible())
        self.assertIn("上昇トレンド", dialog.text())
        self.assertTrue(chart_view.hints)
        view = chart_view.price.viewRange()
        for n in range(dialog.tree.topLevelItemCount()):
            group = dialog.tree.topLevelItem(n)
            for k in range(group.childCount()):
                dialog.tree.setCurrentItem(group.child(k))
        self.assertEqual(chart_view.price.viewRange(), view)
        dialog.close()
        self.assertFalse(chart_view.hints)
        win.analyze_selection()
        self.pick("2914")  # 銘柄を変えると閉じる
        self.assertIsNone(win.analysis)


# 画面の土台だけを借りる。練習側のテストを二重に走らせない
for _name in [n for n in dir(TestPracticeScreen) if n.startswith("test_")]:
    if _name not in TestAnalysisScreen.__dict__:
        setattr(TestAnalysisScreen, _name, None)
del TestPracticeScreen


if __name__ == "__main__":
    unittest.main()


class TestStreak(unittest.TestCase):
    def test_milestone_label_and_reason(self):
        prices = [100 + (i % 2) for i in range(31)] + [101 + i for i in range(1, 10)]   # 最後に9日続けて上昇
        f = next(f for n, f in names(prices).items() if n.startswith("終値の連続上昇"))
        self.assertEqual(f.name, "終値の連続上昇 9日（節目の目安）")
        self.assertIn("一目均衡表", f.reading)
        self.assertIn("根拠", f.reading)
        self.assertEqual(f.direction, an.DOWN)

    def test_between_milestones_and_short(self):
        down = [200 - (i % 2) for i in range(31)] + [199 - i for i in range(1, 12)]
        f = next(f for n, f in names(down).items() if n.startswith("終値の連続下落"))
        self.assertEqual(f.name, "終値の連続下落 11日")
        self.assertIn("直前の節目の目安は9日", f.reading)
        short = [100 + (i % 2) for i in range(31)] + [101 + i for i in range(1, 6)]
        self.assertFalse(any(n.startswith("終値の連続") for n in names(short)))

    def test_reason_row(self):
        from kabutrainer import reasons
        up = [100 + (i % 2) for i in range(31)] + [101 + i for i in range(1, 14)]
        d = chart(up)
        r = [x for x in reasons.reasons(an.analyze(d, 0, len(d) - 1).findings) if x.name.startswith("終値の連続")]
        self.assertTrue(r and "押し目" in r[0].why and r[0].near)
