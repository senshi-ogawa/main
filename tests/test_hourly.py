"""1時間足の取得、表示、練習。先の株価が見えないことを特に確かめる。"""
from __future__ import annotations

import datetime as dt
import json
import unittest

from test_data import StoreCase
from test_practice import OTHER, TOYOTA, USDJPY, TestPracticeScreen, bars

import pandas as pd

from kabutrainer import drawings as dr
from kabutrainer import hourly as hr
from kabutrainer import method_text as mt
from kabutrainer import practice as pr
from kabutrainer.chart_data import ChartData, date_ticks, period_bars
from kabutrainer.data import fetch
from kabutrainer.data.store import Bar
from kabutrainer.ui.fetch_dialog import FetchDialog

D, T = dt.date, dt.datetime


def stock_hours(days):
    """日足から、9時から15時までの1時間足を作る。高値は13時、安値は11時に付ける。"""
    out = []
    for b in days:
        for h in range(9, 16):
            close = b.close if h == 15 else b.open
            out.append(Bar(T.combine(b.date, dt.time(h)), b.open, b.high if h == 13 else max(b.open, close),
                           b.low if h == 11 else min(b.open, close), close, 10))
    return out


def fx_hours(days):
    """日本時間の9時から翌日の8時まで。1時間ごとに 0.01 上がる。"""
    return [Bar(T.combine(b.date, dt.time(9)) + dt.timedelta(hours=n), *(b.open + n / 100,) * 4, 0)
            for b in days for n in range(24)]


class HourSource:
    def __init__(self, frames):
        self.frames, self.calls = frames, []

    def download(self, symbol, start, hourly=False):
        self.calls.append((symbol, start, hourly))
        df = self.frames[symbol]
        return df if start is None else df[df.index >= pd.Timestamp(start)]


def frame(hours, scale=1.0):
    return pd.DataFrame([dict(open=b.open * scale, high=b.high * scale, low=b.low * scale, close=b.close * scale,
                              volume=b.volume, splits=0.0) for b in hours], index=[pd.Timestamp(b.date) for b in hours])


class TestFetchHours(StoreCase):
    def get(self, source, today):
        return fetch.update_prices(self.store, ["7203.T"], source, pause=0, today=today, hourly=True,
                                   progress=lambda m: None, sleep=lambda s: None)

    def test_first_then_only_new_and_today_is_left_out(self):
        hours = stock_hours(bars([100 + i for i in range(30)]))
        source = HourSource({"7203.T": frame(hours[:140])})
        self.assertEqual(self.get(source, hours[133].date.date()).new, 1)
        self.assertEqual(self.store.last_hour("7203.T"), hours[132].date)  # 当日の分は入れない
        source.frames["7203.T"] = frame(hours)
        self.assertEqual(self.get(source, D(2027, 1, 1)).updated, 1)
        self.assertEqual(self.store.hours("7203.T"), hours)
        self.assertEqual([c[2] for c in source.calls], [True, True])
        self.assertIsNone(source.calls[0][1])
        self.assertEqual(self.store.stored_hours(), {"7203.T"})
        self.assertEqual(self.store.stored(), set())  # 日足とは別

    def test_split_and_long_gap_take_everything_again(self):
        hours = stock_hours(bars([100 + i for i in range(20)]))
        source = HourSource({"7203.T": frame(hours)})
        self.get(source, D(2026, 3, 1))
        source.frames["7203.T"] = frame(hours, 0.5)
        r = self.get(source, D(2026, 3, 2))
        self.assertEqual((r.refetched, r.adjusted), (1, ["7203.T"]))
        self.assertEqual(self.store.hours("7203.T")[0].open, 50)
        source.calls.clear()
        self.get(source, D(2029, 1, 1))  # Yahoo で日付を指定できる範囲より前までしか持っていない
        self.assertEqual([c[1] for c in source.calls], [None])

    def test_times_become_japan_time(self):
        index = pd.DatetimeIndex(["2026-01-05 00:00", "2026-01-05 06:00", "2026-01-05 06:30"], tz="UTC")
        raw = pd.DataFrame({"Open": [1, 2, 3], "High": [5, 6, 9], "Low": [1, 1, 0.5], "Close": [2, 3, 4],
                            "Volume": [1, 2, 3]}, index=index)
        got = fetch.frame_to_bars(fetch.normalize_frame(raw, True), D(2026, 1, 6), True)
        self.assertEqual([b.date for b in got], [T(2026, 1, 5, 9), T(2026, 1, 5, 15)])
        self.assertEqual(got[1], Bar(T(2026, 1, 5, 15), 2, 9, 0.5, 4, 5))  # 同じ1時間の足はまとめる


class TestTimes(unittest.TestCase):
    def test_words(self):
        self.assertEqual(hr.words("終値が25日線を上に抜けた。次の日の始値で買う", True),
                         "終値が25本線を上に抜けた。次の足の始値で買う")
        self.assertEqual(hr.words("2026年7月18日と7/18は変えない", True), "2026年7月18日と7/18は変えない")
        self.assertEqual(hr.words("25日線", False), "25日線")
        self.assertEqual((hr.full("2026-07-18T09:00:00"), hr.short("2026-07-18")), ("2026/07/18 9時", "7/18"))

    def test_find_between_days_and_hours(self):
        days = bars([100, 101, 102])
        dates = [b.date for b in stock_hours(days)]
        self.assertEqual(hr.find(dates, days[1].date), 7)
        self.assertEqual(hr.find(dates, days[1].date, last=True), 13)
        self.assertEqual(hr.find([b.date for b in days], dates[8]), 1)
        self.assertIsNone(hr.find(dates, D(2026, 1, 3)))
        night = [b.date for b in fx_hours(days)]
        self.assertEqual(hr.find([b.date for b in days], night[20], fx=True), 0)  # 翌日5時は、前の日の足

    def test_ticks_and_periods(self):
        data = ChartData.from_bars(stock_hours(bars([100] * 40)))
        self.assertTrue(data.hourly)
        self.assertEqual((period_bars(data.dates, "1日"), period_bars(data.dates, "5日")), (7, 35))
        self.assertGreater(period_bars(data.dates, "1ヶ月"), 100)
        self.assertIn("12時", [name for _, name in date_ticks(data.dates, 0, 10, 12)])

    def test_shapes_fit_both_charts(self):
        days = bars([100, 101, 102])
        hours = [b.date for b in stock_hours(days)]
        on_hour = dr.Shape(dr.LINE, [(hours[8], 1.0), (days[2].date, 2.0)])
        self.assertEqual(dr.Shape.from_dict(json.loads(json.dumps(on_hour.to_dict()))), on_hour)
        self.assertEqual([i for i, _ in on_hour.positions([b.date for b in days])], [1, 2])
        self.assertEqual([i for i, _ in on_hour.positions(hours)], [8, 14])
        self.assertFalse(on_hour.visible(hours[13]))
        self.assertTrue(on_hour.visible(hours[14]))
        dr.sketch(dr.Shape(dr.MEASURE, on_hour.points), [(1, 1.0), (2, 2.0)], lambda x, y: (x, y), (100, 100))


class TestHourlyScreen(TestPracticeScreen):
    """親の日足のテストも、1時間足のデータがある状態で通ることを確かめる。"""

    def setUp(self):
        super().setUp()
        self.days = bars([100 + i for i in range(200)])
        for s in (TOYOTA, OTHER):
            self.win.store.write_hours(s.symbol, stock_hours(self.days))
        self.win.store.write_hours(USDJPY.symbol, fx_hours(self.days))

    def begin(self, code="7203", day=100, hour=10):
        self.pick(code)
        self.win.set_interval(hr.HOUR)
        self.win.practice.start(T.combine(self.days[day].date, dt.time(hour)), 1_000_000)
        self.app.processEvents()
        return self.win.practice

    def test_switch_keeps_the_pin(self):
        self.pick("7203")
        chart = self.win.chart
        chart.toggle_pin(190)
        self.win.interval_buttons[hr.HOUR].click()
        self.assertEqual((len(chart.data), chart.pinned), (1400, T.combine(self.days[190].date, dt.time(9))))
        self.assertIn("1,400本", self.win.status.text())
        self.win.interval_buttons[hr.DAY].click()
        self.assertEqual((len(chart.data), chart.pinned), (200, self.days[190].date))

    def test_hour_by_hour_practice(self):
        p = self.begin()
        s, today = p.session, self.days[100].date
        self.assertEqual((s.interval, s.current_date), (hr.HOUR, T.combine(today, dt.time(10))))
        self.assertEqual(self.win.action_box.buttons["next"].text(), "1時間進める ▶")
        p.add_order(1)
        self.assertIn("11時", p._fill_time())
        p.next_day()
        self.assertEqual(s.days[0].fill_date, T.combine(today, dt.time(11)).isoformat())
        self.assertEqual(s.days[0].price, 200)
        self.assertEqual(self.win.chart.data.dates[-1], s.current_date)
        self.assertEqual(p.notes(TOYOTA, self.win.chart.data.dates)[0], [(s.current_date, 1)])
        for _ in range(5):
            p.next_day()  # 15時の次は、翌日の9時
        self.assertEqual(s.current_date, T.combine(self.days[101].date, dt.time(9)))
        p.previous_day()
        self.assertEqual(s.current_date.hour, 15)
        self.assertEqual(p.jump(self.days[103].date), 21)
        self.assertEqual(s.current_date, T.combine(self.days[103].date, dt.time(15)))
        text = pr.export_text(s, p.bars(s, False), p.costs, p.book)
        self.assertIn("使った足: 1時間足", text)
        self.assertNotIn(self.days[104].date.isoformat(), text)
        self.assertEqual(pr.Session.from_dict(json.loads(json.dumps(s.to_dict()))), s)
        self.assertEqual(self.warnings, [])

    def test_daily_chart_hides_the_rest_of_today(self):
        p = self.begin()  # 10時の足まで。高値は13時、安値は11時に付く
        today, before = self.days[100], self.days[99]
        for code in ("7203", "2914"):
            self.win.use_interval(hr.DAY)
            self.win._show(next(s for s in self.win.symbols if s.code == code))
            last = self.win.chart.data
            self.assertEqual(last.dates[-1], today.date)
            self.assertEqual((last.high[-1], last.low[-1], last.close[-1], last.volume[-1]),
                             (today.open, today.open, today.open, 20))
        self.assertEqual(p.quotes()["7203.T"], (today.open, before.close))
        self.assertEqual(p.quotes()["2914.T"][0], before.close)
        self.assertEqual(p.quotes()["USDJPY=X"][0], before.close)
        p.jump(today.date)
        self.assertEqual(hr.days_until(self.win.store, "7203.T", p.session.current_date, False)[-1], today)
        self.assertEqual(p.quotes()["2914.T"][0], today.close)

    def test_fx_day_runs_from_nine_to_eight(self):
        p = self.begin("USD/JPY", hour=9)
        for _ in range(20):
            p.next_day()
        now = p.session.current_date
        self.assertEqual((now.date(), now.hour), (self.days[100].date + dt.timedelta(days=1), 5))
        days = hr.days_until(self.win.store, USDJPY.symbol, now, True)
        self.assertEqual(days[-1].date, self.days[100].date)
        self.assertAlmostEqual(days[-1].close, 200.20)
        self.assertEqual(p.quotes()["7203.T"][0], self.win.store.latest_quotes(now.date() - dt.timedelta(days=1))["7203.T"][0])

    def test_hours_in_a_daily_practice_stop_at_the_day(self):
        self.start()
        p, today = self.win.practice, self.days[99].date
        self.win.set_interval(hr.HOUR)
        self.assertEqual(p.session.interval, hr.DAY)
        self.assertEqual(self.win.chart.data.dates[-1], T.combine(today, dt.time(15)))
        self.win._show(next(s for s in self.win.symbols if s.code == "USD/JPY"))
        self.assertLessEqual(self.win.chart.data.dates[-1], T.combine(today + dt.timedelta(days=1), dt.time(7)))
        p.next_day()
        self.assertEqual(p.session.current_date, self.days[100].date)
        self.assertEqual(p.session.to_dict()["version"], 1)  # 前の版でも開ける
        self.assertNotIn("interval", p.session.to_dict())

    def test_shape_ahead_of_now_is_hidden(self):
        self.begin()
        chart, today = self.win.chart, self.days[100].date
        chart.shapes = [dr.Shape(dr.HLINE, [(T.combine(today, dt.time(h)), 200.0)]) for h in (10, 13)]
        for interval in (hr.HOUR, hr.DAY):
            self.win.use_interval(interval)
            self.win.shape_book.shapes["7203.T"] = list(chart.shapes)
            self.win._show(self.win.current)
            self.assertEqual(len(chart.shown_shapes), 1)

    def test_file_reopens_as_hourly(self):
        p, files = self.begin(), self.win.documents
        p.add_order(1)
        p.next_day()
        path = self.db.parent / "練習.kabu"
        files.save(path)
        current = p.session.current
        files.new()
        self.win.set_interval(hr.DAY)
        files.open(path)
        self.assertEqual((p.session.current, self.win.interval), (current, hr.HOUR))
        self.win.close()
        self.open()
        self.assertEqual(self.warnings, [])

    def test_analysis_and_method_text(self):
        p = self.begin()
        p.add_order(1)
        p.next_day()
        text = mt.write(p.book.find_method(p.session.method), p.book, [p.session], lambda s: p.bars(s, False),
                        p.costs, p.rate_for)
        self.assertIn("1時間足で練習した回が1回ある", text)
        self.assertIn("10時 買い 100株", text)
        self.win.chart.selection = (600, 700)
        self.win.analyze_selection()
        text = self.win.analysis.text()
        self.assertRegex(text.splitlines()[0], r"\d+時 〜 \S+ \d+時")
        self.assertIsNone(self.win.analysis.stats)
        self.assertIn("1時間足の範囲です", "".join(
            w.text() for w in self.win.analysis.findChildren(type(self.win.analysis.detail))))

    def test_no_hours_is_explained(self):
        self.win.store.conn.execute("DELETE FROM hours")
        self.pick("7203")
        self.win.set_interval(hr.HOUR)
        self.assertIsNone(self.win.chart.data)
        self.assertIn("1時間足はまだありません", self.win.status.text())
        with self.assertRaises(ValueError):
            self.win.practice.start(self.days[100].date, 1_000_000)

    def test_opening_hours_fetches_only_that_symbol(self):
        calls = []

        class Process:
            finished = type("S", (), {"connect": lambda *_: None})()

            def start(self, program, args):
                calls.append(args)

        self.win._new_process = Process
        self.win.store.conn.execute("DELETE FROM hours")
        self.start()
        self.win.auto_refresh = True
        self.win.reload()  # 練習中は、株価を変えずに、ない1時間足だけを取る
        self.assertEqual(calls, [])
        self.win.set_interval(hr.HOUR)
        self.assertEqual(calls[0][-3:], ["--symbols", "7203.T", "--hourly-only"])
        self.win.refresher = None

    def test_dialog(self):
        dialog = FetchDialog([TOYOTA], ["7203.T"], {}, self.win)
        self.assertNotIn("--hourly", dialog.arguments())
        dialog.hourly.setChecked(True)
        self.assertEqual(dialog.arguments()[-1], "--hourly")
        self.assertIn("1時間足の保存", dialog.amount.text())
        self.assertTrue(dialog.choice()["hourly"])


if __name__ == "__main__":
    unittest.main()
