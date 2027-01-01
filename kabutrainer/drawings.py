"""チャートに描く図形 (直線・水平線・矩形)。銘柄ごとに、日付と価格で覚える。

画面 (Qt) には依存しない。
"""
from __future__ import annotations

import bisect
import datetime as dt
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Sequence, Tuple

LINE, HLINE, RECT = "line", "hline", "rect"
KINDS = {LINE: "直線", HLINE: "水平線", RECT: "矩形"}
DEFAULT_COLOR = "#1f6fc4"
DEFAULT_WIDTH = 2.0
WIDTHS = (1.0, 2.0, 3.0, 5.0)
FORMAT = 1


@dataclass
class Shape:
    kind: str
    points: List[Tuple[dt.date, float]]   # 水平線は1点、他は2点
    color: str = DEFAULT_COLOR
    width: float = DEFAULT_WIDTH

    def to_dict(self) -> dict:
        return {"kind": self.kind, "points": [[d.isoformat(), p] for d, p in self.points],
                "color": self.color, "width": self.width}

    @classmethod
    def from_dict(cls, d: dict) -> "Shape":
        points = [(dt.date.fromisoformat(x), float(p)) for x, p in d["points"]]
        color, width = str(d["color"]), float(d["width"])
        if d["kind"] not in KINDS or len(points) != (1 if d["kind"] == HLINE else 2) \
                or not all(math.isfinite(p) for _, p in points) \
                or not 0 < width <= 20 or len(color) != 7 or color[0] != "#":
            raise ValueError("図形の記録を読めません")
        int(color[1:], 16)
        return cls(d["kind"], points, color, width)

    def visible(self, last: dt.date) -> bool:
        """last までしか見えていないときに出してよいか。先の日付を含む図形は未来の手がかりになる。"""
        return all(d <= last for d, _ in self.points)

    def positions(self, dates: Sequence[dt.date]) -> List[Tuple[int, float]]:
        """日付を足の番号に直す。その日の足がなければ、次の足にする。"""
        return [(min(bisect.bisect_left(dates, d), len(dates) - 1), p) for d, p in self.points]


def distance(shape: Shape, spots: Sequence[Tuple[float, float]], x: float, y: float) -> float:
    """画面上の点 (x, y) から図形の線までの距離。spots は画面上の位置に直した点。"""
    if shape.kind == HLINE:
        return abs(y - spots[0][1])
    (x0, y0), (x1, y1) = spots
    if shape.kind == LINE:
        return _segment(x0, y0, x1, y1, x, y)
    corners = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return min(_segment(*corners[i], *corners[(i + 1) % 4], x, y) for i in range(4))


def _segment(x0, y0, x1, y1, x, y) -> float:
    dx, dy = x1 - x0, y1 - y0
    size = dx * dx + dy * dy
    t = min(1.0, max(0.0, ((x - x0) * dx + (y - y0) * dy) / size)) if size else 0.0
    return math.hypot(x - x0 - t * dx, y - y0 - t * dy)


class ShapeBook:
    """全銘柄の図形。1つのファイルに保存する。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.shapes: Dict[str, List[Shape]] = {}
        self.broken = False
        try:
            self.shapes = self.parse(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.broken = True

    @staticmethod
    def parse(data: dict) -> Dict[str, List[Shape]]:
        return {str(s): [Shape.from_dict(d) for d in items] for s, items in data["symbols"].items()}

    def to_dict(self) -> dict:
        return {"format": FORMAT, "symbols": {s: [i.to_dict() for i in items]
                                              for s, items in self.shapes.items() if items}}

    def get(self, symbol: str) -> List[Shape]:
        return list(self.shapes.get(symbol, []))

    def set(self, symbol: str, items: List[Shape]) -> None:
        self.shapes[symbol] = list(items)
        self.save()

    def merge(self, other: Dict[str, List[Shape]]) -> int:
        """まだない図形だけを足す。"""
        count = 0
        for symbol, items in other.items():
            mine = self.shapes.setdefault(symbol, [])
            for shape in items:
                if shape not in mine:
                    mine.append(shape)
                    count += 1
        self.save()
        return count

    def save(self) -> None:
        if self.broken:  # 読めなかったファイルは上書きせずに残す
            self.path.replace(self.path.with_suffix(".broken.json"))
            self.broken = False
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(self.path)
