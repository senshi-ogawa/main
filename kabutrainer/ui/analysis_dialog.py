"""「分析」の結果。選んだ項目の根拠を、チャートに線で示す。"""
from __future__ import annotations

from typing import Optional

from PySide6 import QtCore, QtGui, QtWidgets

from ..analysis import DOWN, MATCH, NOTE, UP, Result, as_text, summary
from ..hourly import full, words
from ..pattern_stats import PatternStats
from . import fonts

ROLE = QtCore.Qt.ItemDataRole.UserRole
ARROWS = {UP: ("↑ 上向き", "#d6303a"), DOWN: ("↓ 下向き", "#1f6fc4")}


HOURLY_NOTE = "1時間足の範囲です。日足の手法を、1時間足の本数で当てはめています。過去の成績は日足だけを集計しているので、出していません。"


class AnalysisDialog(QtWidgets.QDialog):
    def __init__(self, result: Result, title: str, chart, parent=None,
                 stats: Optional[PatternStats] = None) -> None:
        super().__init__(parent)
        self.stats = stats
        self.result_data, self.title, self.chart = result, title, chart
        self.dates, self.hourly = chart.data.dates, chart.data.hourly
        self.setWindowTitle("選んだ範囲の分析")
        self.resize(540, 700)
        first, last = result.first, result.last
        head = QtWidgets.QLabel(
            f"<b>{title}</b><br>{full(self.dates[first])} 〜 {full(self.dates[last])}"
            f"（{last - first + 1:,}本）<br>{summary(result)}")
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
                group = groups[f.category] = QtWidgets.QTreeWidgetItem([f.category])
                group.setFlags(QtCore.Qt.ItemFlag.ItemIsEnabled)
                font = group.font(0)
                font.setBold(True)
                group.setFont(0, font)
                self.tree.addTopLevelItem(group)
            arrow, color = ARROWS.get(f.direction, ("― 中立", "#555555"))
            item = QtWidgets.QTreeWidgetItem([f.name, f"{f.score}%", arrow, self._record(f)])
            item.setData(0, ROLE, n)
            item.setToolTip(0, f.name)
            item.setForeground(2, QtGui.QBrush(QtGui.QColor(color)))
            if f.score >= MATCH:
                font = item.font(1)
                font.setBold(True)
                item.setFont(1, font)
            groups[f.category].addChild(item)
            firsts.append(item)
        self.tree.expandAll()
        self.detail = QtWidgets.QLabel()
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(170)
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
        layout.addWidget(self.tree, 1)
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
        self.detail.setText(f"<b>{f.name}</b>（{f.grade}、近さ {f.score}%）<br>{words(f.reading, self.hourly)}"
                            f"<br><b>確かめる点：</b>{words(f.check, self.hourly)}"
                            + (f"<br>{self.stats.sentence(f)}" if self.stats else ""))
        self.chart.show_hint(f.points, f.lines, f.name.split("（")[0])

    def text(self) -> str:
        return words(as_text(self.result_data, self.title, self.dates, self.stats), self.hourly)

    def _copy(self) -> None:
        QtWidgets.QApplication.clipboard().setText(self.text())
        self.copy.setText("コピーしました")

    def closeEvent(self, ev) -> None:
        self.chart.clear_hint()
        super().closeEvent(ev)
