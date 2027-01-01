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
