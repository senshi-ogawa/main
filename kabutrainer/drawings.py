"""チャートに描く図形。銘柄ごとに、日付と価格で覚える。

画面 (Qt) には依存しない。sketch() が、画面上の位置に直した線・塗り・文字の並びを作り、
表示と、クリックされた図形を探すのに同じものを使う。
"""
from __future__ import annotations

import bisect
import datetime as dt
import json
import math
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable, Dict, List, Sequence, Tuple

from .hourly import is_hourly, parse

LINE, ARROW, HLINE, VLINE, CHANNEL, MEASURE = "line", "arrow", "hline", "vline", "channel", "measure"
RECT, ELLIPSE, PENTAGON, TEXT, ICON = "rect", "ellipse", "pentagon", "text", "icon"
FIB, FIB_FAN, FIB_ARC, FIB_TIME, GANN = "fib", "fibfan", "fibarc", "fibtime", "gann"
KINDS = {LINE: "直線", ARROW: "矢印", HLINE: "水平線", VLINE: "垂直線", CHANNEL: "平行線", MEASURE: "計測",
         RECT: "矩形", ELLIPSE: "円", PENTAGON: "五角形", TEXT: "文字", ICON: "アイコン",
         FIB: "フィボナッチ", FIB_FAN: "扇", FIB_ARC: "円弧", FIB_TIME: "時間帯", GANN: "ギャン"}
HINTS = {CHANNEL: "平行な2本の線", MEASURE: "2点の間の本数、日数、値幅、騰落率", FIB: "フィボナッチ・リトレースメント（押し・戻りの目安）",
         FIB_FAN: "フィボナッチ・ファン", FIB_ARC: "フィボナッチ・アーク", FIB_TIME: "フィボナッチ・タイムゾーン",
         GANN: "ギャン・アングル", PENTAGON: "ペンタゴン"}
ONE_POINT = (HLINE, VLINE, TEXT, ICON)           # クリックした1点で決まる
BOXES = (RECT, ELLIPSE, PENTAGON)                # 向かい合う2つの角で決まる
FILLED = BOXES + (CHANNEL,)                      # 中を塗れる
EXTENDED = (LINE, CHANNEL, FIB)                  # 延長できる
WRITTEN = (TEXT, ICON)
DASHES = {"solid": "実線", "dash": "破線", "dot": "点線", "dashdot": "一点鎖線", "dashdotdot": "二点鎖線"}
EXTENDS = {"": "なし", "left": "左", "right": "右", "both": "両方"}
HEADS = {"end": "終点", "start": "始点", "both": "両端"}
LOOKS = {"solid": "塗りつぶし", "outline": "枠だけ", "both": "枠と中を別の色"}


def _regular(n: int, turn: float = 0.0, inner: float = 0.0) -> list:
    """正 n 角形。inner を渡すと、その割合だけへこんだ星形。"""
    steps = 2 * n if inner else n
    return [(r * math.sin(2 * math.pi * k / steps + turn), -r * math.cos(2 * math.pi * k / steps + turn))
            for k in range(steps) for r in (inner if inner and k % 2 else 1.0,)]


def _turned(points: list, quarter: int) -> list:
    """90度ずつ右へ回す。"""
    for _ in range(quarter % 4):
        points = [(-y, x) for x, y in points]
    return points


def _heart() -> list:
    turns = [2 * math.pi * k / 48 for k in range(48)]
    return [(math.sin(t) ** 3, -(13 * math.cos(t) - 5 * math.cos(2 * t) - 2 * math.cos(3 * t) - math.cos(4 * t) + 2.5) / 16)
            for t in turns]


_TRIANGLE = [(0, -0.9), (1, 0.85), (-1, 0.85)]
_ARROW = [(0, -1), (0.9, -0.05), (0.38, -0.05), (0.38, 1), (-0.38, 1), (-0.38, -0.05), (-0.9, -0.05)]
_PLUS = [(-0.3, -1), (0.3, -1), (0.3, -0.3), (1, -0.3), (1, 0.3), (0.3, 0.3),
         (0.3, 1), (-0.3, 1), (-0.3, 0.3), (-1, 0.3), (-1, -0.3), (-0.3, -0.3)]
# アイコンの形。中心が (0, 0)、大きさが -1 から 1 で、y は下向き。記号は記録に使う
ICONS: Dict[str, Tuple[str, list]] = {
    "●": ("丸", _regular(48)), "■": ("四角", [(-0.88, -0.88), (0.88, -0.88), (0.88, 0.88), (-0.88, 0.88)]),
    "◆": ("ひし形", _regular(4)), "⬟": ("五角形", _regular(5)), "⬢": ("六角形", _regular(6)),
    "★": ("星", _regular(5, inner=0.42)), "♥": ("ハート", _heart()),
    "▲": ("三角（上）", _TRIANGLE), "▼": ("三角（下）", _turned(_TRIANGLE, 2)),
    "▶": ("三角（右）", _turned(_TRIANGLE, 1)), "◀": ("三角（左）", _turned(_TRIANGLE, 3)),
    "⬆": ("矢印（上）", _ARROW), "⬇": ("矢印（下）", _turned(_ARROW, 2)),
    "➡": ("矢印（右）", _turned(_ARROW, 1)), "⬅": ("矢印（左）", _turned(_ARROW, 3)),
    "✚": ("十字", _PLUS), "✕": ("バツ", [((x - y) * 0.7071, (x + y) * 0.7071) for x, y in _PLUS]),
    "✔": ("チェック", [(-1, 0.1), (-0.65, -0.25), (-0.3, 0.15), (0.65, -0.8), (1, -0.45), (-0.3, 0.9)]),
    "⚑": ("旗", [(-0.8, -1), (0.95, -0.45), (-0.55, 0.15), (-0.55, 1), (-0.8, 1)]),
}
FIB_LEVELS = {3: (0.382, 0.5, 0.618), 5: (0.236, 0.382, 0.5, 0.618, 0.764)}
GANN_RATIOS = ((1, 8), (1, 4), (1, 3), (1, 2), (1, 1), (2, 1), (3, 1), (4, 1), (8, 1))
DEFAULT_COLOR = "#1f6fc4"
MAX_WIDTH, MAX_HEAD = 20.0, 100.0
OLD_RECT_CLEAR = 89                              # 前の版の矩形の塗りの濃さ
FORMAT = 2
COLOR = re.compile(r"#[0-9a-fA-F]{6}")
Spot = Tuple[float, float]


def _not_after(when, last) -> bool:
    if is_hourly(when) and is_hourly(last):
        return when <= last
    return (when.date() if is_hourly(when) else when) <= (last.date() if is_hourly(last) else last)


@dataclass
class Shape:
    kind: str
    points: List[Tuple[dt.date, float]]   # ONE_POINT は1点、平行線は3点、他は2点
    color: str = DEFAULT_COLOR
    width: float = 2.0
    dash: str = "solid"
    clear: int = 0                        # 線と文字の透過率 (%)
    fill: str = ""                        # 中の色。空なら塗らない
    fill_clear: int = 80
    head_at: str = "end"                  # 矢印の先を付ける所
    head_length: float = 16.0
    head_width: float = 14.0
    extend: str = ""
    levels: int = 5                       # フィボナッチの線の数
    size: int = 16                        # 文字とアイコンの大きさ
    look: str = "solid"                   # アイコンの塗り方
    text: str = ""

    def to_dict(self) -> dict:
        return {**asdict(self), "points": [[d.isoformat(), p] for d, p in self.points]}

    @classmethod
    def from_dict(cls, d: dict) -> "Shape":
        d = dict(d)
        if d["kind"] == RECT and "fill" not in d:
            d.update(fill=d["color"], fill_clear=OLD_RECT_CLEAR)
        points = [(parse(x), float(p)) for x, p in d.pop("points")]
        kind = d.pop("kind")
        if kind not in KINDS or len(points) != count(kind) or not all(math.isfinite(p) for _, p in points):
            raise ValueError("図形の記録を読めません")
        return cls(kind, points, **clean_style(d))

    def visible(self, last: dt.date) -> bool:
        """last までしか見えていないときに出してよいか。先の日付を含む図形は未来の手がかりになる。"""
        return all(_not_after(d, last) for d, _ in self.points)

    def positions(self, dates: Sequence[dt.date]) -> List[Tuple[int, float]]:
        """日付を足の番号に直す。その日の足がなければ、次の足にする。日足と1時間足のどちらに描いた図形も出せる。"""
        hourly = is_hourly(dates[0])

        def key(d):
            if hourly:
                return d if is_hourly(d) else dt.datetime.combine(d, dt.time())
            return d.date() if is_hourly(d) else d

        return [(min(bisect.bisect_left(dates, key(d)), len(dates) - 1), p) for d, p in self.points]


def count(kind: str) -> int:
    """位置を決める点の数。"""
    return 1 if kind in ONE_POINT else 3 if kind == CHANNEL else 2


_CHECKS: Dict[str, Tuple[type, Callable]] = {
    "color": (str, COLOR.fullmatch), "width": (float, lambda v: 0 < v <= MAX_WIDTH),
    "dash": (str, DASHES.__contains__), "clear": (int, lambda v: 0 <= v <= 100),
    "fill": (str, lambda v: not v or COLOR.fullmatch(v)), "fill_clear": (int, lambda v: 0 <= v <= 100),
    "head_at": (str, HEADS.__contains__), "head_length": (float, lambda v: 0 < v <= MAX_HEAD),
    "head_width": (float, lambda v: 0 < v <= MAX_HEAD), "extend": (str, EXTENDS.__contains__),
    "look": (str, LOOKS.__contains__), "levels": (int, FIB_LEVELS.__contains__), "size": (int, lambda v: 6 <= v <= 200),
    "text": (str, lambda v: len(v) <= 1000)}


def clean_style(d: dict) -> dict:
    """色や太さの記録を確かめる。知らない項目は捨て、範囲外なら ValueError。"""
    style = {}
    for name, value in d.items():
        if name in _CHECKS:
            convert, ok = _CHECKS[name]
            style[name] = convert(value)
            if not ok(style[name]):
                raise ValueError("図形の記録を読めません")
    return style


# --- 画面上の形 ---

@dataclass
class Sketch:
    """画面上の位置で表した図形。"""
    lines: List[List[Spot]] = field(default_factory=list)
    area: List[Spot] = field(default_factory=list)                # 塗る範囲
    heads: List[List[Spot]] = field(default_factory=list)         # 矢印の先の三角
    labels: List[Tuple[float, float, str]] = field(default_factory=list)   # 左下の位置と文字
    texts: List[Tuple[float, float, str]] = field(default_factory=list)    # 左上の位置と文字
    solid: List[Spot] = field(default_factory=list)               # 中をクリックしても選べる範囲


def sketch(shape: Shape, positions: Sequence[Tuple[float, float]], to_px: Callable[[float, float], Spot],
           size: Spot, price: Callable[[float], str] = "{:,.1f}".format) -> Sketch:
    """positions は (足の番号, 価格)、to_px はそれを画面上の位置に直す関数、size は画面の幅と高さ。"""
    out = Sketch()
    w, h = size
    spots = [to_px(*p) for p in positions]
    x0, y0 = spots[0]
    kind = shape.kind
    if kind == HLINE:
        out.lines.append([(0, y0), (w, y0)])
    elif kind == VLINE:
        out.lines.append([(x0, 0), (x0, h)])
    elif kind == ICON and shape.text in ICONS:
        half = shape.size / 2
        out.area = out.solid = [(x0 + x * half, y0 + y * half) for x, y in ICONS[shape.text][1]]
        if shape.look != "solid":
            out.lines.append(out.area + out.area[:1])
    elif kind in WRITTEN:
        tw, th = text_size(shape.text, shape.size)
        # アイコンはクリックした所を中心に置く
        out.texts.append((x0 - tw / 2, y0 - th / 2, shape.text) if kind == ICON else (x0, y0, shape.text))
    if kind in ONE_POINT:
        return out

    (i0, p0), (i1, p1) = positions[:2]
    x1, y1 = spots[1]
    start, end = (x0, y0), (x1, y1)
    reach = 2 * (w + h)
    if kind == LINE:
        out.lines.append(_extended(start, end, shape.extend, reach))
    elif kind == ARROW:
        _arrow(out, shape, start, end)
    elif kind == CHANNEL:
        i2, p2 = positions[2]
        gap = p2 - p0 - ((p1 - p0) * (i2 - i0) / (i1 - i0) if i1 != i0 else 0.0)
        second = to_px(i0, p0 + gap), to_px(i1, p1 + gap)
        pair = [_extended(start, end, shape.extend, reach), _extended(*second, shape.extend, reach)]
        out.lines += pair
        out.area = pair[0] + pair[1][::-1]
    elif kind == MEASURE:
        out.lines.append([start, end])
        first, second = (d.date() if is_hourly(d) else d for d, _ in shape.points[:2])
        days = (second - first).days
        rate = f"（{(p1 - p0) / p0:+.2%}）" if p0 > 0 else ""
        sign = "+" if p1 > p0 else "-" if p1 < p0 else ""
        out.labels.append((x1 + 8, y1 - 8, f"{abs(i1 - i0)}本・{abs(days)}日　{sign}{price(abs(p1 - p0))}{rate}"))
    elif kind in BOXES:
        out.area = _box(kind, x0, y0, x1, y1)
        out.lines.append(out.area + out.area[:1])
    elif kind == FIB:
        left, right = min(x0, x1), max(x0, x1)
        left = 0 if shape.extend in ("left", "both") else left
        right = w if shape.extend in ("right", "both") else right
        for r in (0.0, *FIB_LEVELS[shape.levels], 1.0):
            value = p1 + (p0 - p1) * r
            y = to_px(i1, value)[1]
            out.lines.append([(left, y), (right, y)])
            out.labels.append((max(left, 0) + 4, y - 2, f"{r:.1%}　{price(value)}"))
        out.lines.append([start, end])
    elif kind == FIB_FAN:
        out.lines.append([start, end])
        for r in FIB_LEVELS[3]:
            through = (x1, y1 + (y0 - y1) * r)
            out.lines.append(_extended(start, through, "forward", reach))
            out.labels.append((*_leaving(start, through, w, h), f"{r:.1%}"))
    elif kind == FIB_ARC:
        out.lines.append([start, end])
        side = 1 if y0 >= y1 else -1     # 始点のある側に描く
        for r in FIB_LEVELS[3]:
            radius = math.hypot(x1 - x0, y1 - y0) * r
            out.lines.append([(x1 + radius * math.cos(math.pi * k / 48), y1 + side * radius * math.sin(math.pi * k / 48))
                              for k in range(49)])
            out.labels.append((x1 + 4, y1 + side * radius - 2, f"{r:.1%}"))
    elif kind == FIB_TIME:
        unit = i1 - i0
        a, b = 1, 2
        steps = [0, 1]
        while unit and len(steps) < 20:
            a, b = b, a + b
            steps.append(a)
        for n in steps:
            x = to_px(i0 + unit * n, p0)[0]
            if -1 <= x <= w + 1:
                out.lines.append([(x, 0), (x, h)])
                out.labels.append((x + 3, h - 4, str(n)))
    elif kind == GANN:
        for up, across in GANN_RATIOS:
            slope = up / across
            # 終点が 1×1。急な線は横、緩い線は縦を終点に合わせた所を通る
            through = (x0 + (x1 - x0) / slope, y1) if slope > 1 else (x1, y0 + (y1 - y0) * slope)
            out.lines.append(_extended(start, through, "forward", reach))
            out.labels.append((*_leaving(start, through, w, h), f"{up}×{across}"))
    return out


def _extended(a: Spot, b: Spot, where: str, reach: float) -> List[Spot]:
    """a と b を結ぶ線を、画面の外まで延ばす。where の forward は a から b の向き。"""
    dx, dy = b[0] - a[0], b[1] - a[1]
    length = math.hypot(dx, dy)
    if not where or not length:
        return [a, b]
    if where in ("left", "right") and dx < 0:    # 右から左へ描いた線
        where = "backward" if where == "right" else "forward"
    far = reach + max(abs(v) for v in (*a, *b))
    ux, uy = dx / length * far, dy / length * far
    return [(a[0] - ux, a[1] - uy) if where in ("left", "both", "backward") else a,
            (b[0] + ux, b[1] + uy) if where in ("right", "both", "forward") else b]


def _leaving(a: Spot, b: Spot, w: float, h: float) -> Spot:
    """a から b へ延ばした線が画面を出る所。文字が重ならないよう、線が開いた先に付ける。"""
    dx, dy = b[0] - a[0], b[1] - a[1]
    t = min((w - a[0]) / dx if dx > 0 else -a[0] / dx if dx < 0 else math.inf,
            (h - a[1]) / dy if dy > 0 else -a[1] / dy if dy < 0 else math.inf)
    return (a[0] + dx * t, a[1] + dy * t) if 0 < t < math.inf else b


def _arrow(out: Sketch, shape: Shape, a: Spot, b: Spot) -> None:
    length = math.hypot(b[0] - a[0], b[1] - a[1])
    if not length:
        return
    ux, uy = (b[0] - a[0]) / length, (b[1] - a[1]) / length
    ends = {"end": (False, True), "start": (True, False), "both": (True, True)}[shape.head_at]
    head = min(shape.head_length, length / sum(ends))   # 短い矢印では先も縮める
    half = shape.head_width / 2 * head / shape.head_length

    def triangle(tip: Spot, way: int) -> List[Spot]:
        bx, by = tip[0] - way * ux * head, tip[1] - way * uy * head
        return [tip, (bx - uy * half, by + ux * half), (bx + uy * half, by - ux * half)]

    start = (a[0] + ux * head * 0.8, a[1] + uy * head * 0.8) if ends[0] else a   # 先の三角に少し重ねる
    end = (b[0] - ux * head * 0.8, b[1] - uy * head * 0.8) if ends[1] else b
    out.lines.append([start, end])
    if ends[0]:
        out.heads.append(triangle(a, -1))
    if ends[1]:
        out.heads.append(triangle(b, 1))


def _box(kind: str, x0: float, y0: float, x1: float, y1: float) -> List[Spot]:
    if kind == RECT:
        return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, abs(x1 - x0) / 2, abs(y1 - y0) / 2
    steps = 5 if kind == PENTAGON else 72
    turns = [2 * math.pi * k / steps - math.pi / 2 for k in range(steps)]
    return [(cx + rx * math.cos(t), cy + ry * math.sin(t)) for t in turns]


def text_size(text: str, size: float) -> Spot:
    """文字の幅と高さの目安。全角は size、半角はその6割とみる。"""
    rows = text.split("\n")
    wide = max(sum(1.0 if unicodedata.east_asian_width(c) in "WFA" else 0.6 for c in row) for row in rows)
    return wide * size, len(rows) * size * 1.3


def distance(drawn: Sketch, x: float, y: float, size: float = 16) -> float:
    """画面上の点 (x, y) から図形の線までの距離。塗った中は数えない。size は文字の大きさ。"""
    gaps = [_segment(*a, *b, x, y) for line in drawn.lines for a, b in zip(line, line[1:])]
    for tip, b, c in drawn.heads:
        gaps += [_segment(*p, *q, x, y) for p, q in ((tip, b), (tip, c), (b, c))]
    if drawn.solid:
        if _inside(drawn.solid, x, y):
            return 0.0
        gaps += [_segment(*a, *b, x, y) for a, b in zip(drawn.solid, drawn.solid[1:] + drawn.solid[:1])]
    for left, top, text in drawn.texts:
        w, h = text_size(text, size)
        gaps.append(math.hypot(max(left - x, 0, x - left - w), max(top - y, 0, y - top - h)))
    return min(gaps, default=math.inf)


def _inside(points: List[Spot], x: float, y: float) -> bool:
    found = False
    for (x0, y0), (x1, y1) in zip(points, points[1:] + points[:1]):
        if (y0 > y) != (y1 > y) and x < (x1 - x0) * (y - y0) / (y1 - y0) + x0:
            found = not found
    return found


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

    def replace(self, shapes: Dict[str, List[Shape]]) -> None:
        """全銘柄の図形を入れ替える。"""
        self.shapes = dict(shapes)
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
