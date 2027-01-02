"""文字の大きさの拡大・縮小。"""
from __future__ import annotations

import unittest

from test_practice import TestPracticeScreen  # QT_QPA_PLATFORM もここで決まる

from PySide6 import QtGui, QtWidgets

from kabutrainer.ui import fonts


class TestSteps(unittest.TestCase):
    def test_steps_and_sizes(self):
        self.assertEqual(fonts.step(1.0, 1), 1.1)
        self.assertEqual(fonts.step(2.0, 1), 2.0)     # 端ではそのまま
        self.assertEqual(fonts.step(0.8, -1), 0.8)
        self.assertEqual(fonts.nearest("1.19"), 1.2)
        self.assertEqual(fonts.nearest("壊れた値"), 1.0)
        old = fonts.scale
        try:
            fonts.scale = 1.5
            self.assertEqual(fonts.sized("color:red; font-size:14px; x"), "color:red; font-size:21px; x")
            self.assertEqual(fonts.sized("<b style='font-size:16px'>"), "<b style='font-size:24px'>")
        finally:
            fonts.scale = old


class TestFontScreen(TestPracticeScreen):
    def size(self) -> float:
        return QtWidgets.QApplication.font().pointSizeF()

    def test_bigger_smaller_and_kept(self):
        self.start()
        w = self.win
        normal = self.size()
        order = w.action_box.order if hasattr(w.action_box, "order") else None
        w.ribbon.buttons["文字を大きく"].click()
        w.ribbon.buttons["文字を大きく"].click()
        self.assertEqual(fonts.scale, 1.2)
        self.assertAlmostEqual(self.size(), normal * 1.2, places=3)
        self.app.processEvents()
        panel = w.practice.panel
        for part in (panel.history, panel.position, panel.forecast):                # 右下の欄も大きくなる
            self.assertGreater(part.font().pointSizeF(), normal)
        if order is not None:
            self.assertIn("font-size:17px", order.styleSheet())                 # 14px の 1.2倍
        self.assertIn("120%", w.status.text())
        w.close()
        self.open()                                                              # 次に開いても同じ
        self.assertEqual(fonts.scale, 1.2)
        self.assertAlmostEqual(self.size(), normal * 1.2, places=3)
        self.win.ribbon.buttons["元の大きさ"].click()
        self.assertAlmostEqual(self.size(), normal, places=3)
        for _ in range(20):
            self.win.ribbon.buttons["文字を小さく"].click()
        self.assertEqual(fonts.scale, fonts.STEPS[0])
        self.win.set_font_scale(fonts.DEFAULT)


if __name__ == "__main__":
    unittest.main()
