"""指標の計算のテスト。"""
from __future__ import annotations

import unittest

import numpy as np

from kabutrainer import indicators as ind

A = lambda *v: np.array(v, dtype=float)


class TestIndicators(unittest.TestCase):
    def test_moving_averages(self):
        x = A(1, 2, 3, 4, 5)
        np.testing.assert_allclose(ind.sma(x, 3)[2:], [2, 3, 4])
        np.testing.assert_allclose(ind.ema(x, 3)[2:], [2, 3, 4])
        np.testing.assert_allclose(ind.wma(x, 3)[2:], [14 / 6, 20 / 6, 26 / 6])
        for f in (ind.sma, ind.ema, ind.wma):
            self.assertTrue(np.isnan(f(x, 9)).all())

    def test_bollinger_uses_population_deviation(self):
        mid, up, low = ind.bollinger(A(1, 3, 1, 3), 2, 2.0)
        np.testing.assert_allclose((mid[1:], up[1:], low[1:]), ([2] * 3, [4] * 3, [0] * 3))

    def test_sar_follows_trend_and_flips(self):
        high = A(10, 11, 12, 13, 14, 9, 8)
        low = high - 1
        sar = ind.parabolic_sar(high, low, 0.02, 0.2)
        self.assertTrue((sar[1:5] < low[1:5]).all())
        self.assertEqual(sar[5], 14)  # 反転した日はそれまでの最高値

    def test_ichimoku_shifts(self):
        x = np.arange(100, dtype=float)
        tenkan, kijun, a, b, chikou = ind.ichimoku(x, x, x, 9, 26, 52)
        self.assertEqual((len(a), len(b), len(chikou)), (125, 125, 100))
        self.assertEqual(tenkan[8], 4)
        self.assertEqual(a[25 + 25], (tenkan[25] + kijun[25]) / 2)
        self.assertEqual(chikou[0], x[25])
        self.assertTrue(np.isnan(chikou[75:]).all())

    def test_rsi_bounds(self):
        up = np.arange(30, dtype=float)
        self.assertEqual(ind.rsi(up, 14)[-1], 100)
        self.assertEqual(ind.rsi(up[::-1].copy(), 14)[-1], 0)
        self.assertEqual(ind.rsi(np.ones(30), 14)[-1], 50)
        self.assertTrue(np.isnan(ind.rsi(up, 14)[:14]).all())

    def test_macd_and_stochastics(self):
        x = np.arange(60, dtype=float)
        line, signal, hist = ind.macd(x, 12, 26, 9)
        self.assertAlmostEqual(line[-1], 7.0)
        self.assertAlmostEqual(signal[-1], 7.0)
        self.assertTrue(np.isnan(signal[:33]).all())
        k, d = ind.stochastics(x, x, x, 14, 3, 3)
        self.assertEqual((k[-1], d[-1]), (100, 100))
        self.assertTrue(np.isnan(k[:15]).all())

    def test_saved_settings_round_trip_and_ignore_unknown(self):
        item = ind.Indicator.new("bb", period=10)
        again = ind.Indicator.from_dict(item.to_dict())
        self.assertEqual(again, item)
        odd = ind.Indicator.from_dict({"key": "rsi", "params": {"x": 1}, "colors": []})
        self.assertEqual(odd, ind.Indicator.new("rsi"))


if __name__ == "__main__":
    unittest.main()


class TestZigzag(unittest.TestCase):
    def test_follows_the_usual_definition(self):
        # 高値と安値で測る。山は、より高い高値へ移り、5%以上安い安値で決まる
        high = A(100, 104, 103, 106, 102, 100.6, 99, 103, 105, 104.5, 99.5)
        low = high - 1
        turns, pending = ind.zigzag_turns(high, low, 5.0)
        self.assertEqual([(t.bar, t.price, t.kind, t.found) for t in turns],
                         [(0, 99.0, -1, 1), (3, 106.0, 1, 5), (6, 98.0, -1, 7), (8, 105.0, 1, 10)])
        self.assertEqual((pending.bar, pending.price, pending.kind), (10, 98.5, -1))
        # 同じ足で新しい高値と5%の下げが両方起きたら、今の向きを優先して山を移す
        turns, _ = ind.zigzag_turns(A(100, 110, 120), A(99, 109, 100), 5.0)
        self.assertEqual([(t.bar, t.kind) for t in turns], [(0, -1)])

    def test_turns_never_change_with_later_prices(self):
        rng = np.random.default_rng(3)
        close = 1000 * np.exp(np.cumsum(rng.normal(0, 0.02, 600)))
        high, low = close * 1.01, close * 0.99
        full, _ = ind.zigzag_turns(high, low)
        self.assertGreater(len(full), 5)
        kinds = [t.kind for t in full]
        self.assertTrue(all(a != b for a, b in zip(kinds, kinds[1:])))
        for k in (100, 300, 599):
            part, pending = ind.zigzag_turns(high[:k], low[:k])
            self.assertEqual(part, [t for t in full if t.found < k])
            self.assertTrue(pending is None or pending.bar < k)
