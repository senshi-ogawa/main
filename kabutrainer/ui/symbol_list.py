"""銘柄一覧（コード・銘柄名・現在値・変化・変化率）。"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple

from PySide6 import QtCore, QtGui

from ..chart_data import price_decimals
from ..data.store import Symbol
from .chart import DOWN, UP

COLUMNS = ("コード", "銘柄名", "現在値", "変化", "変化率", "★")
STAR = 5


class SymbolModel(QtCore.QAbstractTableModel):
    def __init__(self) -> None:
        super().__init__()
        self.items: List[Symbol] = []
        self.favorites = ()  # お気に入りの銘柄
        self.quotes: Dict[str, Tuple[float, Optional[float]]] = {}

    def set_items(self, items: List[Symbol]) -> None:
        self.beginResetModel()
        self.items = items
        self.endResetModel()

    def rowCount(self, parent=QtCore.QModelIndex()) -> int:
        return 0 if parent.isValid() else len(self.items)

    def columnCount(self, parent=QtCore.QModelIndex()) -> int:
        return 0 if parent.isValid() else len(COLUMNS)

    def headerData(self, section, orientation, role=QtCore.Qt.ItemDataRole.DisplayRole):
        if orientation == QtCore.Qt.Orientation.Horizontal and role == QtCore.Qt.ItemDataRole.DisplayRole:
            return COLUMNS[section]
        return None

    def data(self, index, role=QtCore.Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        s, col = self.items[index.row()], index.column()
        if col == STAR:
            on = s.symbol in self.favorites
            if role == QtCore.Qt.ItemDataRole.DisplayRole:
                return "★" if on else "☆"
            if role == QtCore.Qt.ItemDataRole.ForegroundRole:
                return QtGui.QColor("#e0a000" if on else "#999999")
            if role == QtCore.Qt.ItemDataRole.TextAlignmentRole:
                return int(QtCore.Qt.AlignmentFlag.AlignCenter)
            if role == QtCore.Qt.ItemDataRole.ToolTipRole:
                return "お気に入りから外す" if on else "お気に入りに入れる"
            return None
        last, prev = self.quotes.get(s.symbol, (None, None))
        diff = last - prev if last is not None and prev else None
        if role == QtCore.Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return s.code
            if col == 1:
                return s.name
            if last is None:
                return "-"
            digits = price_decimals(s, last)
            if col == 2:
                return f"{last:,.{digits}f}"
            if diff is None:
                return "-"
            return f"{diff:+,.{digits}f}" if col == 3 else f"{diff / prev:+.2%}"
        if role == QtCore.Qt.ItemDataRole.TextAlignmentRole and col >= 2:
            return int(QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter)
        if role == QtCore.Qt.ItemDataRole.ForegroundRole and col >= 3 and diff:
            return QtGui.QColor(UP if diff > 0 else DOWN)
        if role == QtCore.Qt.ItemDataRole.ToolTipRole:
            return "  ".join(t for t in (s.code, s.name, s.market, s.sector) if t)
        return None
