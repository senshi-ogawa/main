"""「分析」の結果。選んだ項目の根拠を、チャートに線で示す。"""
from __future__ import annotations

import re
import sys
from html import escape
from typing import Optional

from PySide6 import QtCore, QtGui, QtWidgets

from ..analysis import (DEFINITION_COLOR, DOWN, MATCH, NOTE, UP, Result, as_text, definition, definition_html,
                        summary)
from ..hourly import full, words
from ..pattern_stats import PatternStats
from ..technique import MINE
from . import fonts
from .technique_dialog import OWN_COLOR, OWN_TITLE

ROLE = QtCore.Qt.ItemDataRole.UserRole
ARROWS = {UP: ("↑ 上向き", "#d6303a"), DOWN: ("↓ 下向き", "#1f6fc4")}


HOURLY_NOTE = "1時間足の範囲です。日足の手法を、1時間足の本数で当てはめています。過去の成績は日足だけを集計しているので、出していません。"


PAST_NOTE = "最新の足を含まない範囲なので、過去の形の確認です。最後の足まで選ぶと、今後の見通しになります。"


def keep_in_front(window: QtWidgets.QWidget) -> None:
    """開いたままチャートを操作できる別の窓を、アプリの画面より常に手前に出す。表示する前に呼ぶ。

    Windows では、親のある窓はもともと親より手前に出る。Mac では、チャートを押すと後ろに隠れるので、
    道具の窓 (Tool) にする。ほかのアプリの上にはかぶさらず、ほかのアプリを使っている間は隠れる。
    """
    if sys.platform == "darwin":
        window.setWindowFlag(QtCore.Qt.WindowType.Tool, True)


class AnalysisDialog(QtWidgets.QDialog):
    """forecast が文章なら、今後の見通しを主に出し、その根拠になった手法を下に並べる。None なら過去の範囲の分析。"""
    more = QtCore.Signal()

    def __init__(self, result: Result, title: str, chart, parent=None,
                 stats: Optional[PatternStats] = None, forecast: Optional[str] = None) -> None:
        super().__init__(parent)
        keep_in_front(self)
        self.stats, self.forecast = stats, forecast
        self.result_data, self.title, self.chart = result, title, chart
        self.dates, self.hourly = chart.data.dates, chart.data.hourly
        self.setWindowTitle("選んだ範囲の分析" if forecast is None else "今後の見通し")
        room = self.screen().availableGeometry().height() - 120
        self.resize(560, 700 if forecast is None else max(600, min(900, room)))
        first, last = result.first, result.last
        head = QtWidgets.QLabel(
            f"<b>{title}</b><br>{full(self.dates[first])} 〜 {full(self.dates[last])}"
            f"（{last - first + 1:,}本）<br>"
            + (f"{summary(result)}<br>{PAST_NOTE}" if forecast is None else ""))
        head.setWordWrap(True)

        self.tree = QtWidgets.QTreeWidget()
        self.tree.setHeaderLabels(["手法", "近さ", "一般的な見方", "過去の成績"])
        header = self.tree.header()
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QtWidgets.QHeaderView.ResizeMode.Stretch)
        header.resizeSection(1, 62)
        header.resizeSection(2, 92)
        header.resizeSection(3, 92)
        self.tree.headerItem().setToolTip(3, "20日後に見方どおりに動いた割合（かっこ内はいつもの割合）")
        groups = {}
        firsts = []
        for n, f in enumerate(result.findings):
            if f.category not in groups:
                mine = f.category == MINE
                group = groups[f.category] = QtWidgets.QTreeWidgetItem([OWN_TITLE if mine else f.category])
                group.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
                if mine:
                    group.setForeground(0, QtGui.QBrush(QtGui.QColor(OWN_COLOR)))
                self.tree.addTopLevelItem(group)
            arrow, color = ARROWS.get(f.direction, ("― 中立", "#555555"))
            item = QtWidgets.QTreeWidgetItem([f.name, f"{f.score}%", arrow, self._record(f)])
            item.setData(0, ROLE, n)
            item.setToolTip(0, fonts.tip(f.name))
            item.setForeground(2, QtGui.QBrush(QtGui.QColor(color)))
            if f.score >= MATCH:
                font = item.font(1)
                font.setBold(True)
                item.setFont(1, font)
            groups[f.category].addChild(item)
            if definition(f.name):   # すぐ下の行に、法則の定義を赤い太字で出す
                rule = QtWidgets.QTreeWidgetItem(item, [definition(f.name)])
                rule.setFirstColumnSpanned(True)
                rule.setData(0, ROLE, n)
                rule.setToolTip(0, definition(f.name))
                rule.setForeground(0, QtGui.QBrush(QtGui.QColor(DEFINITION_COLOR)))
                font = rule.font(0)
                font.setBold(True)
                rule.setFont(0, font)
            firsts.append(item)
        self.tree.expandAll()
        self.detail = QtWidgets.QLabel()
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(170 if forecast is None else 90)
        self.detail.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
        self.detail.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
        note = QtWidgets.QLabel("<br>".join(([HOURLY_NOTE] if self.hourly else []) + result.notes + ([stats.note] if stats else []) + [NOTE]))
        note.setWordWrap(True)
        fonts.style(note, "color:#666; font-size:11px;")
        self.copy = QtWidgets.QPushButton("結果をコピー")
        self.copy.clicked.connect(self._copy)
        close = QtWidgets.QPushButton("閉じる")
        close.clicked.connect(self.close)
        bottom = QtWidgets.QHBoxLayout()
        bottom.addWidget(self.copy)
        bottom.addStretch(1)
        bottom.addWidget(close)
        layout = QtWidgets.QVBoxLayout(self)
        layout.addWidget(head)
        if forecast is None:
            layout.addWidget(self.tree, 1)
        else:
            self.outlook = QtWidgets.QLabel()
            self.outlook.setTextFormat(QtCore.Qt.TextFormat.RichText)
            self.outlook.setWordWrap(True)
            self.outlook.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop)
            self.outlook.setContentsMargins(6, 6, 6, 6)
            self.outlook.setStyleSheet("background:white; color:#222;")
            self.outlook.linkActivated.connect(lambda _: self.more.emit())
            around = QtWidgets.QScrollArea()
            around.setWidgetResizable(True)
            around.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            around.setWidget(self.outlook)
            layout.addWidget(around, 5)
            layout.addWidget(QtWidgets.QLabel("<b>根拠にした手法</b>（選ぶと、チャートに場所を示します）"))
            layout.addWidget(self.tree, 2)
        layout.addWidget(self.detail)
        layout.addWidget(note)
        layout.addLayout(bottom)
        self.tree.currentItemChanged.connect(lambda item, _old: self._show(item))
        self.tree.itemClicked.connect(lambda item, _col: self._show(item))  # 同じ行でも、もう一度示す
        self.finished.connect(lambda _: self.chart.clear_hint())
        if firsts:
            self.tree.setCurrentItem(firsts[0])

    def _record(self, finding) -> str:
        s = self.stats.get(finding) if self.stats else None
        d = finding.direction
        return f"{s.hit(d):.0%}（{s.base(d):.0%}）" if s and d else "―"

    def _show(self, item) -> None:
        n = item.data(0, ROLE) if item else None
        if n is None:
            return
        f = self.result_data.findings[n]
        reading, check = (escape(words(t, self.hourly)) for t in (f.reading, f.check))
        self.detail.setText(f"<b>{escape(f.name)}</b>（{f.grade}、近さ {f.score}%）{definition_html(f.name)}<br>{reading}"
                            f"<br><b>確かめる点：</b>{check}"
                            + (f"<br>{self.stats.sentence(f)}" if self.stats else ""))
        self.chart.show_hint(f.points, f.lines, f.name.split("（")[0], definition_html(f.name))

    def set_forecast(self, html: str) -> None:
        if self.forecast is not None:
            self.forecast = html
            self.outlook.setText(html)

    def text(self) -> str:
        plain = ""
        if self.forecast:
            page = QtGui.QTextDocument()
            page.setHtml(re.sub(r"<p[^>]*><a .*?</p>", "", self.forecast))
            plain = page.toPlainText() + "\n\n"
        return plain + words(as_text(self.result_data, self.title, self.dates, self.stats), self.hourly)

    def _copy(self) -> None:
        QtWidgets.QApplication.clipboard().setText(self.text())
        self.copy.setText("コピーしました")

    def closeEvent(self, ev) -> None:
        self.chart.clear_hint()
        super().closeEvent(ev)
