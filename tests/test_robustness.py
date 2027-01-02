"""配布前の見直しで見つけた不具合と、思いがけない使い方でも壊れないことのテスト。

- 保存ファイルが壊れていても、アプリが起動できる
- 株価データに0円の日や、高値・安値の食い違いがあっても、おかしな約定をしない
- 同じ足で同じ向きに2回建てた分を、1つの建玉として選んで決済できる
- 長い日付ジャンプで、保存を足ごとに繰り返さない
- 売買をでたらめな順に重ねても、計算が壊れない
"""
from __future__ import annotations

import datetime as dt
import json
import math
import random
import time
import unittest
from pathlib import Path

import pandas as pd

from test_practice import TestPracticeScreen, bars, session  # QT_QPA_PLATFORM もここで決まる

from kabutrainer import practice as pr
from kabutrainer.data import fetch
from kabutrainer.data.store import Bar
from kabutrainer.ui.method_dialog import MethodDialog
from kabutrainer import rules as rl

GARBAGE = {
    "空": b"", "null": b"null", "リスト": b"[]", "数": b"42", "文字": b'"x"',
    "途中で切れた": b'{"a": [1, 2', "UTF-8でない": b"\xff\xfe\x00garbage",
    "型が違う": b'{"symbol": 1, "days": 5, "tiers": "a", "deposits": [[1]]}',
    "がらくたのリスト": b'[1, null, "a", {"b": 2}]',
}


def ohlc(rows, start=dt.date(2026, 1, 5)):
    base = bars([0] * len(rows), start)
    return [Bar(b.date, o, h, l, c, 1000) for b, (o, h, l, c) in zip(base, rows)]


class TestBrokenFiles(TestPracticeScreen):
    """壊れたファイルがあっても起動でき、練習を始められる。"""

    def check_starts(self, name: str, data: bytes, current: str = "") -> None:
        self.win.close()
        path = Path(self.tmp.name) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        if current:
            (Path(self.tmp.name) / "practices" / "current").write_text(current, encoding="utf-8")
        self.open()
        self.start()
        self.win.practice.add_order(1)
        self.win.practice.next_day()
        self.assertEqual(len(self.win.practice.session.days), 1)

    def test_broken_practice_record(self):
        for label, data in GARBAGE.items():
            with self.subTest(label):
                self.check_starts("practices/abc.json", data, current="abc")

    def test_broken_current_pointer(self):
        for label, data in GARBAGE.items():
            with self.subTest(label):
                self.check_starts("practices/current", data)

    def test_broken_costs(self):
        for label, data in {**GARBAGE, "段の形が違う": b'{"tiers": [[1]]}'}.items():
            with self.subTest(label):
                self.check_starts("costs.json", data)
                self.assertEqual(self.win.practice.costs, pr.Costs())

    def test_other_settings_files(self):
        for name in ("indicators.json", "drawings.json", "favorites.json", "rulebook.json",
                     "techniques.json", "pattern_stats.json", "window.ini"):
            for label, data in GARBAGE.items():
                with self.subTest(f"{name} {label}"):
                    self.check_starts(name, data)

    def test_import_wrong_record_file(self):
        path = Path(self.tmp.name) / "wrong.json"
        for data in (b"[]", b"null", b'{"sessions": 3}', b'{"sessions": [1]}'):
            path.write_bytes(data)
            with self.assertRaises(ValueError):
                self.win.practice.import_records(path, lambda s: True)
            self.assertFalse(self.win.practice.import_settings(path))


class TestSessionFile(unittest.TestCase):
    def test_from_dict_rejects_wrong_shapes(self):
        good = session().to_dict()
        for wrong in ([], None, 3, {**good, "days": 5}, {**good, "days": [1]},
                      {**good, "deposits": [["2026-01-05"]]}, {**good, "symbol": None},
                      {**good, "unit": 0}, {**good, "days": [{"date": "2026-01-05", "order": "100"}]},
                      {**good, "reserves": [{"placed": "2026-01-05", "order": 100, "price": "x"}]}):
            with self.assertRaises(ValueError):
                pr.Session.from_dict(wrong)
        self.assertEqual(pr.Session.from_dict(good).deposits, [["2026-01-05", 1_000_000]])

    def test_to_dict_is_the_same_as_before(self):
        s = session()
        costs = pr.Costs()
        b = bars([100 + i for i in range(10)])
        s.advance(b, 100, "メモ", costs)
        s.place(-100, pr.LIMIT, 120, "close", costs)
        s.advance(b, 0, "", costs)
        from dataclasses import asdict
        expected = asdict(s)  # 以前の書き方 (asdict) と同じ中身になる
        for item in expected["days"] + expected["reserves"]:
            item.pop("credit")
        expected["version"] = 3
        self.assertEqual(s.to_dict(), expected)
        self.assertEqual(pr.Session.from_dict(json.loads(json.dumps(s.to_dict()))), s)


class TestBadPrices(unittest.TestCase):
    def test_download_drops_zero_prices_and_fixes_high_low(self):
        idx = pd.DatetimeIndex(["2026-01-05", "2026-01-06", "2026-01-07"])
        raw = pd.DataFrame({"Open": [100.0, 0.0, 101.0], "High": [99.0, 0.0, 103.0],
                            "Low": [101.0, 0.0, 100.0], "Close": [100.5, 0.0, 102.0],
                            "Volume": [1, 0, 1]}, index=idx)
        out = fetch.normalize_frame(raw)
        self.assertEqual(len(out), 2)                       # 0円の日は捨てる
        first = out.iloc[0]
        self.assertEqual((first["high"], first["low"]), (101.0, 99.0))  # 高値・安値を入れ直す

    def test_zero_open_does_not_fill(self):
        costs = pr.Costs(tiers=pr.FEE_PRESETS["楽天証券 超割コース（現物・参考値）"])
        b = ohlc([(100, 101, 99, 100), (0, 0, 0, 0), (100, 101, 99, 100)])
        s = session()
        day = s.advance(b, 100, "", costs)
        self.assertIn("0以下", day.rejected)
        self.assertEqual(s.account(costs).qty, 0)


class TestSameBarLots(unittest.TestCase):
    def test_two_buys_on_one_bar_become_one_lot(self):
        costs = pr.Costs()
        b = ohlc([(100, 101, 99, 100), (100, 101, 90, 95), (95, 96, 94, 95), (95, 96, 94, 95)])
        s = session()
        s.place(100, pr.LIMIT, 92, "open", costs)   # 2本目の中で 92
        s.advance(b, 100, "", costs)                # 2本目の始値 100
        lots = s.account(costs).lots
        self.assertEqual(lots, [[b[1].date.isoformat(), 200, 96.0, 1.0, False]])
        s.advance(b, -200, "", costs, lots=[[lots[0][0], 200]], mode="close")
        a = s.account(costs)
        self.assertEqual((a.lots, a.realized), ([], -200.0))


class TestLongJump(TestPracticeScreen):
    def test_jump_saves_once(self):
        self.start()
        practice = self.win.practice
        saved = []
        original = practice.files.save
        practice.files.save = lambda s: (saved.append(s.current), original(s))
        self.assertEqual(practice.jump(bars([0] * 150)[-1].date), 50)
        self.assertEqual(len(saved), 1)
        self.assertEqual(practice.files.current().current, practice.session.current)

    def test_long_session_is_not_slow(self):
        s = session()
        costs = pr.Costs()
        b = bars([100 + (i % 30) for i in range(3000)])
        t = time.perf_counter()
        for i in range(2999):
            s.advance(b, 100 if i % 50 == 0 else 0, "", costs)
        s.to_dict()
        self.assertLess(time.perf_counter() - t, 20)


class TestMethodDialogRemove(TestPracticeScreen):
    def test_remove_every_method(self):
        dialog = MethodDialog([rl.sample_method()], "sample1", self.win)
        dialog.add()
        dialog.list.setCurrentRow(0)
        dialog.remove()
        self.assertEqual((len(dialog.methods), dialog.list.currentRow()), (1, 0))
        self.assertEqual(dialog.methods[0].name, "新しい手法")
        dialog.remove()
        self.assertEqual((dialog.methods, dialog.chosen), ([], ""))
        dialog.accept()


class TestRandomTrading(unittest.TestCase):
    """でたらめな順に注文・予約・取り消し・入金・1日戻るを重ね、決まりが崩れないかを見る。"""

    def random_bars(self, rng: random.Random, n: int) -> list:
        out, p, d = [], rng.choice([1.0, 50, 1000, 30000]), dt.date(2020, 1, 6)
        for _ in range(n):
            d += dt.timedelta(days=rng.choice([1, 1, 1, 3]))
            o = max(0.01, p * (1 + rng.gauss(0, 0.03)))
            c = max(0.01, o * (1 + rng.gauss(0, 0.03)))
            h, l = max(o, c) * (1 + abs(rng.gauss(0, 0.01))), min(o, c) * (1 - abs(rng.gauss(0, 0.01)))
            out.append(Bar(d, round(o, 2), round(h, 2), round(l, 2), round(c, 2), rng.randint(0, 10 ** 6)))
            p = c
        return out

    def test_random_sequences(self):
        for seed in range(300):
            with self.subTest(seed=seed):
                self.run_one(random.Random(seed))

    def run_one(self, rng: random.Random) -> None:
        fx = rng.random() < 0.3
        unit = 1000 if fx else 100
        b = self.random_bars(rng, rng.randint(5, 40))
        costs = pr.Costs(tiers=rng.choice(list(pr.FEE_PRESETS.values())), tax=rng.random() < 0.5)
        s = pr.Session("USDJPY=X" if fx else "7203.T", "c", "n", "fx" if fx else "stock", unit,
                       b[0].date.isoformat(), b[0].date.isoformat())
        s.deposit(rng.choice([1, 10_000, 1_000_000, 10 ** 9]))
        for _ in range(rng.randint(5, 60)):
            op = rng.random()
            try:
                if op < 0.5:
                    before = json.dumps(s.to_dict(), sort_keys=True)
                    s.advance(b, rng.choice([0, 0, 1, -1, 2, -2, 5, -5]) * unit, "",
                              costs, mode=rng.choice(["", "", "open", "close"]),
                              credit=not fx and rng.random() < 0.3)
                    if rng.random() < 0.2:  # 1日戻ると、進む前とまったく同じに戻る
                        s.back()
                        after = s.to_dict()
                        after["undone"] -= 1
                        # 株式分割の目印は、どの日の株価でもよいので、戻さない
                        after["basis"] = json.loads(before)["basis"]
                        self.assertEqual(json.dumps(after, sort_keys=True), before)
                elif op < 0.7:
                    ref = next((x for x in b if x.date.isoformat() == s.current), b[-1]).close
                    s.place(rng.choice([1, -1, 3, -3]) * unit, rng.choice([pr.LIMIT, pr.STOP]),
                            round(ref * (1 + rng.gauss(0, 0.05)), 2), rng.choice(["open", "close"]), costs,
                            credit=not fx and rng.random() < 0.3)
                elif op < 0.8 and s.waiting():
                    s.cancel(rng.choice(s.waiting()).id)
                elif op < 0.85:
                    s.deposit(rng.choice([1, 1000, 10 ** 6]))
                elif s.days:
                    s.back()
            except ValueError:
                pass
            a = s.account(costs)
            every = s.accounts(costs)                # まとめて作った口座は、日ごとに作ったものと同じ
            for date in {"2000-01-01", s.current, *(d.fill_date for d in s.fills())}:
                self.assertEqual(every.at(date), s.account(costs, date))
            self.assertTrue(all(math.isfinite(v) for v in (a.cash, a.realized, a.fees, a.tax)))
            self.assertTrue(all(lot[1] % unit == 0 for lot in a.lots))
            for r in s.reserves:
                self.assertTrue(not r.fill_date or r.fill_date > r.placed)
            for r in s.waiting():
                if r.mode == "close":
                    self.assertTrue(a.side(-1 if r.order > 0 else 1)[0])
            if not fx:  # 現物の買いは、持っている株数より多く売れない
                self.assertGreaterEqual(a.side(1)[0], 0)
            copy = pr.Session.from_dict(json.loads(json.dumps(s.to_dict())))
            self.assertEqual(copy.account(costs), a)
            pr.export_text(s, b, costs)


if __name__ == "__main__":
    unittest.main()
