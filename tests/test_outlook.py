"""今後の見通し。"""
from __future__ import annotations

import datetime as dt
import unittest

import numpy as np

from test_practice import TestPracticeScreen, TOYOTA  # QT_QPA_PLATFORM もここで決まる

from kabutrainer import outlook as ol
from kabutrainer.chart_data import ChartData
from kabutrainer.data.store import Bar


def walk(n: int, seed: int = 1) -> ChartData:
    rng = np.random.default_rng(seed)
    close = 1000 * np.exp(np.cumsum(rng.normal(0, 0.015, n)))
    dates = [dt.date(2006, 1, 1) + dt.timedelta(days=i) for i in range(n)]
    return ChartData(dates, close, close * 1.01, close * 0.99, close, np.full(n, 1000.0))


def cut(d: ChartData, n: int) -> ChartData:
    return ChartData(d.dates[:n], d.open[:n], d.high[:n], d.low[:n], d.close[:n], d.volume[:n])


class TestOutlook(unittest.TestCase):
    def test_order_and_totals(self):
        for days in ol.HORIZONS:
            look = ol.read(walk(2500), days)
            self.assertEqual(sum(s.count for s in look.scenarios), look.total)
            self.assertAlmostEqual(sum(s.base for s in look.scenarios), 1)
            shares = [s.share for s in look.scenarios]
            self.assertEqual(shares, sorted(shares, reverse=True))
            self.assertGreaterEqual(look.trial.tries, 20)

    def test_outcomes_match_a_plain_count(self):
        d, days = walk(400), 5
        past = ol._past(d)
        kinds, _final = ol._outcomes(d, past, days)
        for i in range(ol.BACK, 400 - days):
            steps = np.diff(np.log(d.close[i - ol.BACK:i + 1]))
            move = np.log(d.close[i + 1:i + days + 1] / d.close[i]) / (steps.std() * days ** 0.5)
            end, top, bottom = move[-1], move.max(), move.min()
            want = (1 if bottom < -0.5 else 0) if end > 0.5 else (3 if top > 0.5 else 4) if end < -0.5 else 2
            self.assertEqual(kinds[i], want)
        self.assertTrue((kinds[-days:] == -1).all())     # 結果がまだ分からない日は数えない

    def test_finds_a_repeating_pattern(self):
        """決まった形を繰り返す株価なら、次の動きを1位に出し、過去の試しでも当たる。"""
        t = np.arange(2000)
        close = 1000 * np.exp(0.1 * np.sin(t * 2 * np.pi / 80) + np.random.default_rng(2).normal(0, 0.001, 2000))
        d = ChartData(walk(2000).dates, close, close * 1.01, close * 0.99, close, close)
        look = ol.read(cut(d, 1981), 20)                 # 谷のところ。次の20本は上がる
        self.assertEqual(look.scenarios[0].kind, 0 if close[2000 - 1] > close[1980] else 4)
        self.assertGreater(look.trial.hits, look.trial.plain)

    def test_short_or_flat_data(self):
        for n in (0, 1, 59, 61, 62, 100):
            self.assertIsNone(ol.read(walk(n), 20))
        d = walk(500)
        flat = ChartData(d.dates, *[np.full(500, 100.0)] * 5)
        self.assertIsNone(ol.read(flat, 20))
        self.assertIn("出せません", ol.to_html(None, [], flat, 1, 20))


class TestOutlookScreen(TestPracticeScreen):
    def test_tab(self):
        d = walk(900)
        self.win.store.write_bars(TOYOTA.symbol, [
            Bar(*x, 1000) for x in zip(d.dates, d.open, d.high, d.low, d.close)], replace_all=True)
        self.pick("7203")
        p = self.win.practice
        p.start(d.dates[700], 1_000_000)
        panel = p.panel
        panel.tabs.setCurrentWidget(panel.outlook_page)
        text = panel.outlook.text()
        self.assertIn("1位", text)
        self.assertEqual(len(p.outlook_data[0]), 701)     # 練習日より先の株価は渡さない
        p.next_day()
        self.assertNotEqual(panel.outlook.text(), text)
        panel.outlook_days.setCurrentIndex(0)
        p._outlook_days_chosen(0)
        self.assertIn("5日後までの見通し", panel.outlook.text())
        p.toggle_advice()
        self.assertIn("隠しています", panel.outlook.text())
        p.toggle_advice()
        self.win.close()
        self.open()
        self.assertEqual(self.win.practice.panel.outlook_days.currentData(), 5)


if __name__ == "__main__":
    unittest.main()
