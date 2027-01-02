"""画面の文字の大きさ。文字だけを拡大・縮小し、ボタンの配置などはそのまま。

アプリ全体の標準の文字と、スタイルシートや文章の中で px で決めた文字の両方を、同じ倍率で変える。
"""
from __future__ import annotations

import re
from html import escape

from PySide6 import QtGui, QtWidgets

STEPS = (0.8, 0.9, 1.0, 1.1, 1.2, 1.3, 1.4, 1.6, 1.8, 2.0)
DEFAULT = 1.0
_SIZE = re.compile(r"font-size:\s*(\d+(?:\.\d+)?)px")
_BASE = "kabu_base_sheet"   # 倍率を掛ける前のスタイルシートを、部品に覚えておく名前

scale = DEFAULT


def px(n: float, by: float = 0) -> int:
    """n px の文字を、今の倍率 (by があればその倍率) にした大きさ。"""
    return max(6, round(n * (by or scale)))


def sized(text: str, by: float = 0) -> str:
    """スタイルシートや文章の中の font-size:Npx を、今の倍率にする。"""
    return _SIZE.sub(lambda m: f"font-size:{px(float(m.group(1)), by)}px", text)


def style(widget: QtWidgets.QWidget, sheet: str) -> None:
    """文字の大きさを倍率に合わせるスタイルシート。倍率を変えたときにも掛け直す。"""
    widget.setProperty(_BASE, sheet)
    widget.setStyleSheet(sized(sheet))


def restyle(parent: QtWidgets.QWidget, by: float) -> None:
    """parent の中の部品だけを、倍率 by にする。"""
    for widget in parent.findChildren(QtWidgets.QWidget):
        sheet = widget.property(_BASE)
        if sheet is not None and widget.styleSheet() != sized(sheet, by):
            widget.setStyleSheet(sized(sheet, by))


def tip(text: str) -> str:
    """利用者が書いた文章を、吹き出しにそのまま出す。< や & があっても、書式とみなされないようにする。"""
    return escape(text).replace("\n", "<br>") if QtGui.Qt.mightBeRichText(text) else text


def nearest(value) -> float:
    try:
        value = float(value)
    except (TypeError, ValueError):
        return DEFAULT
    return min(STEPS, key=lambda s: abs(s - value))


def step(current: float, direction: int) -> float:
    """一段大きく (+1) か小さく (-1)。端ではそのまま。"""
    i = STEPS.index(nearest(current)) + direction
    return STEPS[min(len(STEPS) - 1, max(0, i))]


def apply(value: float) -> None:
    """倍率を変え、アプリの標準の文字と、今ある部品のスタイルシートに掛ける。"""
    global scale
    scale = nearest(value)
    app = QtWidgets.QApplication.instance()
    if app is None:
        return
    base = app.property("kabu_base_point")
    if not base:
        base = QtGui.QFont(app.font()).pointSizeF()
        if base <= 0:
            base = 13.0
        app.setProperty("kabu_base_point", base)
    if abs(app.font().pointSizeF() - float(base) * scale) < 0.01:
        return  # 変わらなければ、部品を掛け直さない（起動のたびに全部の部品をたどらない）
    font = QtGui.QFont(app.font())
    font.setPointSizeF(float(base) * scale)
    app.setFont(font)
    # スタイルシートを持つ部品には、標準の文字の変更が届かないので、掛け直して新しい文字にする
    for widget in app.allWidgets():
        sheet = widget.property(_BASE)
        if sheet is not None:
            widget.setStyleSheet(sized(sheet))
        elif widget.styleSheet():
            widget.setStyleSheet(widget.styleSheet())
