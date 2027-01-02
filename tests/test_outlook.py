"""今後の見通し。"""
from __future__ import annotations

import datetime as dt
import unittest
from pathlib import Path

import numpy as np

from test_practice import TestPracticeScreen, TOYOTA  # QT_QPA_PLATFORM もここで決まる

from kabutrainer import analysis as an
from kabutrainer import averages as av
from kabutrainer import indicators as ind
from kabutrainer import lineup as lu
from kabutrainer import outlook as ol
from kabutrainer import reasons as rs
from kabutrainer.chart_data import ChartData
from kabutrainer.data.store import Bar
from kabutrainer.pattern_stats import PatternStats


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
            self.assertAlmostEqual(sum(s.share for s in look.scenarios), 1)
            shares = [s.share for s in look.scenarios]
            self.assertEqual(shares, sorted(shares, reverse=True))
            self.assertGreaterEqual(look.trial.tries, 20)

    def test_outcomes_match_a_plain_count(self):
        d, days = walk(400), 5
        past = ol._past(d)
        kinds, _final = ol._outcomes(d, past, days)
        for i in range(80, 400 - days):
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


def found(name, direction, score=90, category=an.AVERAGE):
    return an.Finding(category, name, score, direction, "読み方。続き", "")


class TestReasons(unittest.TestCase):
    def test_methods_decide_the_support(self):
        flow = found("ゴールデンクロス（5日線と25日線）", 1)
        hot = found("RSIの買われすぎ", -1, category=an.OSCILLATOR)
        box = found("ボックス相場（レンジ）", 0, category=an.FORM)
        down = found("下降トレンド", -1, category=an.TREND)
        for items, best in (([flow], rs.UPWARD), ([down], rs.DOWNWARD), ([box], rs.SIDE), ([flow, hot], rs.DIP)):
            share = rs.support(rs.reasons(items))
            self.assertAlmostEqual(sum(share), 1)
            self.assertEqual(share.index(max(share)), best)
        self.assertEqual(rs.support([]), [0.2] * 5)
        items = rs.reasons([flow, hot])
        self.assertEqual([r.name for r in rs.backing(items, rs.DIP)], [flow.name, hot.name])
        self.assertEqual(rs.backing(rs.reasons([flow]), rs.DIP), [])      # 目先の根拠がなければ出さない
        self.assertEqual(items[0].why, "短い平均線が長い平均線を上に抜けた")
        self.assertEqual(rs.reasons([found("新しい手法", 1)])[0].why, "読み方")
        twice = rs.reasons([flow, found("パーフェクトオーダー（上昇）", 1, 80)])
        self.assertAlmostEqual(twice[0].weight / twice[1].weight, 0.9 / 0.4)   # 似た手法の2つ目は半分
        self.assertAlmostEqual(sum(r.weight for r in twice), rs.SHARES[rs.AVERAGES])

    def test_every_known_method_has_a_short_reason(self):
        for key in PatternStats.load(Path("/なし")).data["patterns"]:
            name, direction = key.rsplit("|", 1)
            why = rs.reasons([found(name, int(direction))])[0].why
            self.assertNotEqual(why, "読み方", key)
            self.assertLessEqual(len(why), 30)

    def test_methods_move_the_share(self):
        base = np.array([0.33, 0.04, 0.37, 0.04, 0.22])
        share = ol._blend(np.round(base * 50), base, [1, 0, 0, 0, 0])
        self.assertEqual(share.argmax(), rs.UPWARD)
        self.assertAlmostEqual(share.sum(), 1)


class TestLineup(unittest.TestCase):
    def test_the_core_is_always_read(self):
        for seed in range(20):
            d = walk(400, seed)
            used = rs.reasons(ol.examine(d, 399).findings)
            self.assertLessEqual({rs.CANDLES, rs.AVERAGES}, {r.tier for r in used})
            for t, most in enumerate(rs.SHARES):
                self.assertLessEqual(sum(r.weight for r in used if r.tier == t), most + 1e-9)

    def test_directions(self):
        up = 1000 * 1.004 ** np.arange(300)
        for close, side in ((up, 1), (up[::-1], -1)):
            d = ChartData(walk(300).dates, close, close * 1.01, close * 0.99, close, close)
            self.assertEqual({f.direction for f in lu.candles(d) + lu.averages(d)}, {side})

    def test_counts_past_levels(self):
        """100と110の間を行き来した後は、上も下も、何度も止まった節目になる。"""
        close = 105 + 5 * np.sin(np.arange(260) * 2 * np.pi / 40)
        d = ChartData(walk(260).dates, close, close + 1, close - 1, close, close)
        above, below = lu.levels(d)
        self.assertEqual((above.name, above.direction, below.name, below.direction), (lu.ABOVE, -1, lu.BELOW, 1))
        self.assertIn("0回抜け", above.reading)

    def test_selected_width_is_kept_in_reach(self):
        self.assertEqual([ol.span(a, 999) for a in (995, 900, 0)], [60, 100, 400])
        self.assertIsNotNone(ol.read(walk(900), 20, 400))


class TestAverages(unittest.TestCase):
    @staticmethod
    def shown(*periods, key="sma"):
        return [ind.Indicator.new(key, period=p) for p in periods] + [ind.Indicator.new("volume")]

    def test_pick(self):
        for periods, want in (((75, 5, 25), (5, 25, 75)), ((10, 20), (10, 20)), ((30,), (1, 30)), ((), (5, 25, 75)),
                              ((5, 10, 25, 75, 200), (5, 25, 200)), ((20, 20), (1, 20))):
            self.assertEqual(tuple(x.period for x in av.pick(self.shown(*periods))), want)
        self.assertEqual(av.pick(self.shown(5, 25, 75)), av.STANDARD)
        self.assertEqual(av.pick(self.shown(9, key="ema"))[1].label, "EMA 9日線")

    def test_methods_use_the_chosen_periods(self):
        d = walk(1500)
        for items in (self.shown(10, 20, 60), self.shown(13, 26, key="ema"), self.shown(30), self.shown(300, 400, 500)):
            lines = av.pick(items)
            look = ol.read(d, 20, lines=lines)
            names = "".join(r.name + r.why for r in look.used if r.tier == rs.AVERAGES)
            self.assertIn(lines[1].label, names)
            self.assertNotRegex(names, r"(?<!\d)(5|25|75)日線")
            at = ol.examine(d, 1499, lines=lines)                     # 切り出して計算しても、チャートの線と同じ値
            for f in at.findings:
                if f.name.startswith(lu.FLOW):
                    for line, x in zip(f.lines, lines[-2:]):
                        self.assertAlmostEqual(line[-1][1] / x.values(d.close)[-1], 1, 3)

    def test_standard_names_match_the_bundled_record(self):
        keys = PatternStats.load(Path("/なし")).data["patterns"]
        names = {f"{f.name}|{f.direction}" for s in range(30) for f in an.analyze(walk(400, s), 340, 399).findings
                 if f.category == an.AVERAGE and not f.name.startswith(an.GRANVILLE)}   # 新しい手法は、まだ集計がない
        self.assertTrue(names and names <= set(keys), names - set(keys))


class TestOutlookScreen(TestPracticeScreen):
    def test_follows_the_lines_on_the_chart(self):
        d = walk(900)
        self.win.store.write_bars(TOYOTA.symbol, [
            Bar(*x, 1000) for x in zip(d.dates, d.open, d.high, d.low, d.close)], replace_all=True)
        self.pick("7203")
        p = self.win.practice
        p.start(d.dates[700], 1_000_000)
        self.assertIn("5日線・25日線・75日線（チャートの設定）", p.panel.outlook.text())
        self.win.chart.selection = (600, 700)
        self.win.analyze_selection()
        self.win.set_indicators(TestAverages.shown(12, 48))
        self.assertIsNone(self.win.analysis)                     # 前の線での結果は閉じる
        for text in (p.panel.outlook.text(), p.panel.position.text()):
            self.assertIn("12日線", text)
            self.assertIn("48日線", text)
            self.assertNotIn("75日線", text)
        self.win.chart.selection = (600, 650)
        self.win.analyze_selection()
        self.assertNotIn("75日線", self.win.analysis.text())
        self.win.set_indicators([])
        self.assertIn("チャートに線がない", p.panel.outlook.text())

    def test_analysis_with_the_latest_bar_is_the_same_forecast(self):
        d = walk(900)
        self.win.store.write_bars(TOYOTA.symbol, [
            Bar(*x, 1000) for x in zip(d.dates, d.open, d.high, d.low, d.close)], replace_all=True)
        self.pick("7203")
        p, chart = self.win.practice, self.win.chart
        p.start(d.dates[700], 1_000_000)
        self.assertIs(p.panel.tabs.currentWidget(), p.panel.outlook_page)     # 初めに見える
        chart.selection = (580, 700)
        self.win.analyze_selection()
        dialog = self.win.analysis
        self.assertIn("直近121本", dialog.outlook.text())
        self.assertEqual(dialog.outlook.text(), p.panel.outlook.text())
        self.assertNotIn("3位", dialog.outlook.text())
        dialog.outlook.linkActivated.emit("more")
        self.assertIn("5位", dialog.outlook.text())
        self.assertEqual(dialog.outlook.text(), p.panel.outlook.text())
        self.assertIn("1位", dialog.text())
        p.set_show_advice(False)                                # タブだけを隠す
        self.assertIn("1位", dialog.outlook.text())
        self.assertNotIn("1位", p.panel.outlook.text())
        p.set_show_advice(True)
        p.next_day()
        self.assertIsNone(self.win.analysis)
        self.assertIn("直近60本", p.panel.outlook.text())
        chart.selection = (580, 690)                            # 最新の足を含まない
        self.win.analyze_selection()
        self.assertIsNone(self.win.analysis.forecast)
        self.assertIn("直近60本", p.panel.outlook.text())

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
        self.assertIn("根拠", text)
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


class TestOwnTechniques(unittest.TestCase):
    """読み込んだ手法を、見通しの根拠に使う。"""

    def own(self):
        from kabutrainer import technique as tq
        return tq.read("""[{"name": "自分の線", "summary": "s", "lines": [{"label": "20日高値", "price": "highest(high, 20)", "level": 1}]},
        {"name": "自分のレンジ", "summary": "s", "ranges": [{"label": "上寄り", "low": "close", "high": "close * 1.1", "days": 5}]},
        {"name": "自分の助言", "summary": "s", "advice": [{"when": "1", "text": "押し目買いの場面です。"},
                                                          {"when": "1", "text": "様子を見ます。", "direction": "down"}]},
        {"name": "向きのない助言", "summary": "s", "advice": [{"when": "1", "text": "様子を見ます。"}]}]""")

    def test_become_reasons(self):
        d = walk(2500)
        own = self.own()
        look = ol.read(d, 5, own=own)
        mine = [r for r in look.used if r.tier == rs.MINE]
        names = {r.name for r in mine}
        self.assertIn("自分のレンジ（予想レンジ）", names)
        self.assertIn("自分の助言（助言）", names)
        self.assertNotIn("向きのない助言（助言）", names)
        self.assertEqual(next(r for r in mine if r.name.startswith("自分のレンジ")).direction, an.UP)
        self.assertEqual(next(r for r in mine if r.name.startswith("自分の助言")).direction, an.UP)  # 最初に出た助言
        self.assertLessEqual(sum(r.weight for r in mine), rs.SHARES[rs.MINE] + 1e-9)
        self.assertEqual(look.stages[-1][0], "登録した手法も見ると")
        html = ol.to_html(look, [], d, 0, 5)
        self.assertIn("登録した手法", html)
        plain = ol.read(d, 5)
        self.assertFalse(any(r.tier == rs.MINE for r in plain.used))
        self.assertEqual(len(plain.stages), 3)

    def test_line_touch(self):
        from kabutrainer import technique as tq
        d = walk(300)
        t = tq.read('{"name": "上の線", "summary": "s", "lines": [{"label": "線", "price": "close * 1.001"}]}')
        f = tq.findings(t, d)
        crossed = d.close[-2] > d.close[-1] * 1.001     # 前の日が線より上なら、線を割ったと見る
        self.assertEqual((len(f), f[0].direction, f[0].near), (1, an.DOWN, not crossed))
        t = tq.read('{"name": "抜けた線", "summary": "s", "lines": [{"label": "線", "price": "(close + ago(close, 1)) / 2"}]}')
        f = tq.findings(t, d)
        side = 1 if d.close[-1] > d.close[-2] else -1
        self.assertEqual((f[0].direction, f[0].near), (side, False))

    def test_bad_direction(self):
        from kabutrainer import technique as tq
        from kabutrainer.formula import FormulaError
        with self.assertRaises(FormulaError):
            tq.read('{"name": "x", "summary": "s", "advice": [{"text": "t", "direction": "sideways"}]}')

    def test_own_techniques_not_built(self):
        """利用者が読み込んだ手法は、アプリ（リポジトリとインストーラー）に入れない。"""
        from kabutrainer import technique as tq
        self.assertFalse(any(t.own for t in tq.BUILT_IN))
        root = Path(__file__).resolve().parent.parent
        self.assertFalse(list(root.glob("**/techniques*.json")))
        self.assertIn("techniques*.json", (root / ".gitignore").read_text())


def path(points, noise=0.0005, seed=3) -> ChartData:
    """折れ線をつないだ株価。points は (本数, 値段)。"""
    close = np.concatenate([np.linspace(a, b, n, endpoint=False) for (n, a), (_m, b) in zip(points, points[1:])]
                           + [[points[-1][1]]])
    close = close * np.exp(np.random.default_rng(seed).normal(0, noise, len(close)))
    dates = [dt.date(2010, 1, 1) + dt.timedelta(days=i) for i in range(len(close))]
    return ChartData(dates, close, close * 1.003, close * 0.997, close, np.full(len(close), 1000.0))


class TestElliottGranville(unittest.TestCase):
    def names(self, d, width=None):
        return [f.name for f in an.analyze(d, len(d) - (width or len(d)), len(d) - 1).findings]

    def test_elliott_five_waves(self):
        # 第1波 100→120、第2波 →110、第3波 →145、第4波 →135、第5波 →155
        d = path([(10, 100), (10, 120), (10, 110), (15, 145), (8, 135), (10, 155), (1, 155)])
        self.assertIn("エリオット波動（上げの第5波）", self.names(d))
        # 第4波が第1波の高値に入り込めば、5つの波とは数えない
        d = path([(10, 100), (10, 120), (10, 110), (15, 145), (8, 118), (10, 155), (1, 155)])
        self.assertNotIn("エリオット波動（上げの第5波）", self.names(d))
        # 下げの第3波の途中
        d = path([(10, 200), (10, 180), (10, 190), (10, 160), (1, 160)])
        found = [f for f in an.analyze(d, 0, len(d) - 1).findings if f.name.startswith("エリオット")]
        self.assertEqual([(f.name, f.direction) for f in found], [("エリオット波動（下げの第3波）", an.DOWN)])
        self.assertTrue(rs.reasons(found)[0].why)

    def test_granville(self):
        # 上向きの25日線を、終値がいったん割ってまた上に戻る（買い②）
        d = path([(80, 100), (20, 130), (4, 124), (3, 133), (1, 134)], noise=0.0)
        found = [f for f in an.analyze(d, len(d) - 60, len(d) - 1).findings if f.name.startswith("グランビル")]
        self.assertIn("グランビルの法則 買い②（25日線）", [f.name for f in found])
        self.assertTrue(all(rs._row(f.name) for f in found))
        rule = "（上向きの平均線を価格がいったん下回り、また上に戻ったら買い）"
        self.assertEqual(an.definition("グランビルの法則 買い②（25日線）"), rule)
        self.assertIn(f"買い②（25日線）{rule}", an.as_text(an.analyze(d, len(d) - 60, len(d) - 1), "題", d.dates))

    def test_granville_definition_is_shown_in_red_and_bold(self):
        names = [row[0] for row in rs._TABLE if row[0].startswith(an.GRANVILLE)]
        self.assertEqual(len(names), 8)
        self.assertEqual(len({an.definition(f"{n}（25日線）") for n in names} - {""}), 8)   # 8つとも定義がある
        self.assertEqual(an.definition("ゴールデンクロス"), "")
        reason = rs.Reason(f"{names[0]}（25日線）", "理由", an.UP, False, 0.1, rs.AVERAGES)
        html = ol._scenario(1, ol.Scenario(0, 10, 0.5, 0.4, 1, 2, [reason]), 1)
        self.assertIn(f"{names[0]}（25日線）</b><span style='color:#d00000; font-weight:bold;'>（平均線が", html)
        other = ol._scenario(1, ol.Scenario(0, 10, 0.5, 0.4, 1, 2, [reason._replace(name="ゴールデンクロス")]), 1)
        self.assertIn("ゴールデンクロス</b>：理由", other)
        # 下向きの線から大きく下に離れる（買い④）
        d = path([(200, 100), (60, 100), (40, 80), (5, 60), (1, 58)], noise=0.004)
        self.assertTrue(any(n.startswith("グランビルの法則 買い④") for n in self.names(d, 60)))
