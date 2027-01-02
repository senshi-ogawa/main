"""予想の手法のデータベース。節目の価格、予想レンジ、状況に応じた助言を、式と文章で登録する。

画面 (Qt) には依存しない。手法はプログラムではなくデータなので、後からいくつでも読み込める。
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import asdict, dataclass, field
from html import escape
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional, Sequence, Tuple

from .chart_data import ChartData
from .formula import GUIDE, FormulaError, Market, evaluate, parse

FORMAT = 1
CATEGORIES = ("節目の価格", "予想レンジ", "状況の助言")
SAMPLES, PAST = 80, 250   # 当たった割合を調べる回数の上限と、さかのぼる日数
LEAST = 20                # これより少ない回数では、割合を出さない
MAX_ITEMS = 30            # 1つの手法に入れられる線や助言の数
OWN = "own:"              # 利用者が読み込んだ手法の番号の頭
# 節目の重要度。手法の線ごとに決め、ほかの手法の線と重なると上がる
LEVELS = {1: "重要", 2: "普通", 3: "参考"}
LEVEL_MARKS = {1: "◎", 2: "○", 3: "・"}
LEVEL_COLORS = {1: "#b3261e", 2: "#8a5a00", 3: "#888"}


@dataclass
class Technique:
    name: str
    category: str
    summary: str                       # どういう考え方か
    reading: str = ""                  # 見方、使い方
    caution: str = ""                  # 当てにならない場面
    source: str = ""                   # 出典
    lines: List[dict] = field(default_factory=list)    # {"label", "price", "level"}
    ranges: List[dict] = field(default_factory=list)   # {"label", "low", "high", "days"}
    advice: List[dict] = field(default_factory=list)   # {"when", "text"}
    id: str = ""

    @property
    def own(self) -> bool:
        return self.id.startswith(OWN)

    def to_dict(self) -> dict:
        return {k: v for k, v in asdict(self).items() if v and k != "id"}

    @classmethod
    def from_dict(cls, d: dict) -> "Technique":
        """読み込んだ手法。間違いがあれば、どこかを書いた FormulaError を出す。"""
        if not isinstance(d, dict):
            raise FormulaError("手法は { } で書きます")

        def text(source: dict, key: str, limit: int, need: bool = False) -> str:
            value = source.get(key, "")
            if not isinstance(value, str) or (need and not value.strip()):
                raise FormulaError(f"「{key}」を文字で書いてください")
            if len(value) > limit:
                raise FormulaError(f"「{key}」は{limit}文字までです")
            return value.strip()

        def items(key: str) -> List[dict]:
            value = d.get(key, [])
            if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
                raise FormulaError(f"「{key}」は [ {{ }} ] の形で書きます")
            if len(value) > MAX_ITEMS:
                raise FormulaError(f"「{key}」は{MAX_ITEMS}個までです")
            return value

        def formula(source: dict, key: str) -> str:
            value = source.get(key)
            value = str(value) if type(value) in (int, float) else value
            parse(value if isinstance(value, str) else "")
            return value.strip()

        name = text(d, "name", 60, True)
        try:
            out = cls(name, text(d, "category", 30) or CATEGORIES[0], text(d, "summary", 2000, True),
                      text(d, "reading", 2000), text(d, "caution", 1000), text(d, "source", 300), id=OWN + name)
            for x in items("lines"):
                level = x.get("level", 2)
                if type(level) is not int or level not in LEVELS:
                    raise FormulaError("「level」は 1（重要）、2（普通）、3（参考）のどれかで書きます")
                out.lines.append({"label": text(x, "label", 40, True), "price": formula(x, "price"), "level": level})
            for x in items("ranges"):
                days = x.get("days", 1)
                if type(days) is not int or not 1 <= days <= 250:
                    raise FormulaError("「days」は1から250までの整数で書きます")
                out.ranges.append({"label": text(x, "label", 40, True), "low": formula(x, "low"),
                                   "high": formula(x, "high"), "days": days})
            for x in items("advice"):
                words = text(x, "text", 500, True)
                for part, _percent in PLACE.findall(words):
                    parse(part)
                item = {"when": formula(x, "when") if x.get("when") not in (None, "") else "1", "text": words}
                side = x.get("direction")
                if side not in (None, ""):
                    if side not in ("up", "down"):
                        raise FormulaError("「direction」は up（上向き）か down（下向き）で書きます")
                    item["direction"] = side
                out.advice.append(item)
            if not (out.lines or out.ranges or out.advice):
                raise FormulaError("「lines」「ranges」「advice」のどれかが必要です")
        except FormulaError as e:
            raise FormulaError(f"「{name}」: {e}") from None
        return out


PLACE = re.compile(r"\{([^{}]+?)(:%)?\}")  # 助言の文の中の式。{式} は価格、{式:%} は割合


class Line(NamedTuple):
    price: float
    label: str
    technique: str
    level: int = 2


class Range(NamedTuple):
    low: float
    high: float
    days: int
    label: str
    technique: str
    hits: int       # 過去に、days 日後の終値が範囲に入った回数
    tries: int


class Result(NamedTuple):
    lines: List[Line]
    ranges: List[Range]
    advice: List[Tuple[str, str]]   # (手法の名前, 文)
    silent: List[str]               # 選んでいるが、今は何も出ない手法


def _track(market: Market, low: str, high: str, days: int) -> Tuple[int, int]:
    """過去の同じ計算が当たった回数。どの日の範囲も、その日までの株価だけで出す。"""
    last = len(market) - 1 - days
    first = max(0, last - PAST + 1)
    step = max(1, math.ceil((last - first + 1) / SAMPLES))
    hits = tries = 0
    for i in range(last, first - 1, -step):
        a, b = evaluate(low, market, i), evaluate(high, market, i)
        if a == a and b == b:
            tries += 1
            hits += bool(min(a, b) <= market.data.close[i + days] <= max(a, b))
    return hits, tries


def fill(text: str, market: Market, decimals: int) -> Optional[str]:
    """文の中の式を値にする。計算できない式があれば None。"""
    missing = []

    def put(m: re.Match) -> str:
        value = evaluate(m[1], market)
        if value != value:
            missing.append(m[1])
            return ""
        return f"{value:.1%}" if m[2] else f"{value:,.{decimals}f}"

    out = PLACE.sub(put, text)
    return None if missing else out


def run(techniques: Sequence[Technique], data: ChartData, decimals: int, track: bool = True) -> Result:
    """最後の足の時点の節目、予想レンジ、助言。"""
    out = Result([], [], [], [])
    if not len(data):
        return out
    market = Market(data)
    for t in techniques:
        before = len(out.lines) + len(out.ranges) + len(out.advice)
        for x in t.lines:
            price = evaluate(x["price"], market)
            if price > 0:
                out.lines.append(Line(price, x["label"], t.name, x.get("level", 2)))
        for x in t.ranges:
            a, b = evaluate(x["low"], market), evaluate(x["high"], market)
            if a == a and b == b and max(a, b) > 0:
                hits, tries = _track(market, x["low"], x["high"], x["days"]) if track else (0, 0)
                out.ranges.append(Range(min(a, b), max(a, b), x["days"], x["label"], t.name, hits, tries))
        for x in t.advice:
            when = evaluate(x["when"], market)
            words = fill(x["text"], market, decimals) if when == when and when else None
            if words:
                out.advice.append((t.name, words))
        if before == len(out.lines) + len(out.ranges) + len(out.advice):
            out.silent.append(t.name)
    out.lines.sort(key=lambda x: -x.price)
    out.ranges.sort(key=lambda x: (x.days, x.high - x.low))
    return out


def gathered(lines: Sequence[Line], width: float,
             levels: Sequence[int] = tuple(LEVELS)) -> List[Tuple[float, str, int, int]]:
    """ほぼ同じ価格の線をまとめる。(価格, 名前, 重なった手法の数, 重要度)。高い順。

    重要度は、まとめた線のうち最も重要なもの。手法が重なると上がる（下の式）。levels に入る重要度だけを返す。
    """
    groups: List[List[Line]] = []
    for line in lines:
        if groups and groups[-1][0].price - line.price <= width:
            groups[-1].append(line)
        else:
            groups.append([line])
    out = []
    for g in groups:
        count = len({x.technique for x in g})
        level = min(x.level for x in g)
        if count >= 3:                  # 3つ以上の手法が重なれば、1つ上げる
            level = max(1, level - 1)
        elif count == 2 and level == 3:  # 2つなら、参考を普通にするだけ（偶然の重なりで重要にしない）
            level = 2
        if level in levels:
            out.append((sum(x.price for x in g) / len(g), "、".join(dict.fromkeys(x.label for x in g)), count, level))
    return out


def near_width(data: ChartData) -> float:
    """同じ価格とみなす幅。1日の平均の値幅の1割。"""
    return float((data.high[-20:] - data.low[-20:]).mean()) * 0.1 if len(data) else 0.0


def to_html(result: Result, data: ChartData, decimals: int, levels: Sequence[int] = tuple(LEVELS)) -> str:
    """練習パネルに出す文章。読み込んだ手法の文字は、そのままの文字として出す。levels は出す節目の重要度。"""
    now = float(data.close[-1])
    cell = "<td style='padding-right:8px;'>"
    html = ""
    found = gathered(result.lines, near_width(data), levels)
    hidden = len(gathered(result.lines, near_width(data))) - len(found)
    if result.lines:
        rows, shown = [], False
        here = f"<tr style='background:#fff3c4;'>{cell}<b>{now:,.{decimals}f}</b></td>{cell}</td><td><b>今の終値</b></td></tr>"
        for price, name, count, level in found:
            if not shown and price <= now:
                rows.append(here)
                shown = True
            many = f" <b style='color:#8a5a00;'>{count}つの手法が重なる</b>" if count > 1 else ""
            rows.append(f"<tr>{cell}<b>{price:,.{decimals}f}</b></td>{cell}{price / now - 1:+.1%}</td>"
                        f"<td><span style='color:{LEVEL_COLORS[level]};'>{LEVEL_MARKS[level]}{LEVELS[level]}</span> "
                        f"{escape(name)}{many}</td></tr>")
        note = f"<span style='color:#888;'>（隠している重要度の節目が{hidden}本あります）</span>" if hidden else ""
        html += f"<p style='margin:0 0 2px 0;'><b>節目の価格</b> {note}</p><table cellspacing='0' cellpadding='1'>" \
                + "".join(rows + ([] if shown else [here])) + "</table>"
    if result.ranges:
        html += "<p style='margin:8px 0 2px 0;'><b>予想レンジ</b></p>"
        for r in result.ranges:
            past = f"過去1年で同じ計算をすると、{r.tries}回のうち{r.hits / r.tries:.0%}が範囲に入りました" \
                if r.tries >= LEAST else "過去の株価が少なく、当たった割合は出せません"
            html += (f"<p style='margin:0 0 4px 0;'>{r.days}日後：<b>{r.low:,.{decimals}f} 〜 {r.high:,.{decimals}f}</b>"
                     f"（{escape(r.label)}）<br><span style='color:#555;'>{past}</span></p>")
    if result.advice:
        html += "<p style='margin:8px 0 2px 0;'><b>助言</b></p>" + "".join(
            f"<p style='margin:0 0 3px 0;'>・{escape(words)}<span style='color:#777;'>（{escape(name)}）</span></p>"
            for name, words in result.advice)
    if result.silent:
        html += f"<p style='margin:8px 0 0 0; color:#777;'>今は当てはまらない手法：{escape('、'.join(result.silent))}</p>"
    return html + "<p style='margin:8px 0 0 0; color:#777;'>過去の株価からの計算で、そのとおりに動くことを約束するものではありません。</p>"


def describe(t: Technique) -> str:
    """手法を選ぶ画面に出す説明。"""
    def block(title: str, text: str) -> str:
        return f"<p><b>{title}</b><br>{escape(text).replace(chr(10), '<br>')}</p>" if text else ""

    rows = [f"{x['label']}（{LEVELS[x.get('level', 2)]}）＝ {x['price']}" for x in t.lines]
    rows += [f"{x['label']}（{x['days']}日後）＝ {x['low']} 〜 {x['high']}" for x in t.ranges]
    rows += [(f"{x['when']} のとき：" if x["when"] != "1" else "いつも：") + x["text"] for x in t.advice]
    return (f"<h3>{escape(t.name)}</h3>" + block("考え方", t.summary) + block("見方", t.reading)
            + block("気をつけること", t.caution) + block("出典", t.source) + block("計算", "\n".join(rows)))


# --- 読み込み ---

EXAMPLE = """{
 "name": "20日の高値と安値",
 "category": "節目の価格",
 "summary": "過去20日の最も高い値段と安い値段を、売りと買いがぶつかりやすい価格と見る。",
 "reading": "上の線を終値で抜けたら、上げの勢いが出たと見る。",
 "caution": "行ったり来たりの相場では、抜けてもすぐ戻ることが多い。",
 "source": "ドンチアン・チャネル",
 "lines": [{"label": "20日の高値", "price": "highest(high, 20)", "level": 3}, {"label": "20日の安値", "price": "lowest(low, 20)", "level": 3}],
 "ranges": [{"label": "平均の値幅の2倍", "low": "close - 2 * atr(14)", "high": "close + 2 * atr(14)", "days": 5}],
 "advice": [{"when": "close >= highest(high, 20) * 0.98", "text": "20日の高値 {highest(high, 20)} まで、あと {highest(high, 20) / close - 1:%} です。"}]
}"""


def request(material: str) -> str:
    """手法の説明を、読み込める形に直してもらうためのAIへの依頼文。"""
    return f"""株価の予想の手法を、練習アプリに登録できる形（JSON）に直してください。

## 守ってほしいこと
- 答えは、JSONだけを1つの ```json の枠に入れて書いてください。手法が複数あるときは [ ] で並べます。
- 使える値と関数は、下の一覧にあるものだけです。一覧にない計算が必要な部分は、式にせず summary か caution に「この部分は計算できない」と書いてください。
- 説明文は本の文章を写さず、あなたの言葉で短くまとめてください。元の本や考案者が分かれば source に書いてください。
- 日数などの数字が手法の中で決まっていないときは、よく使われる値を入れ、そのことを reading に書いてください。
- 必ず当たるような書き方はせず、当てにならない場面を caution に書いてください。

## 形
- name 名前、category 分類（{' / '.join(CATEGORIES)}、ほかの名前も可）、summary 考え方、reading 見方、caution 気をつけること、source 出典
- lines: チャートに横線で出す節目。label と price（式）と level（重要度。1 重要、2 普通、3 参考。よく意識される長い期間の節目ほど 1 に近くする）
- ranges: 予想レンジ。label、low と high（式）、days（何日後の範囲か。整数）
- advice: 条件が成り立つ日に出す助言。when（式。いつも出すなら "1"）と text。text の中の {{式}} は価格、{{式:%}} は割合に置き換わります。上がりやすい場面の助言なら direction に "up"、下がりやすい場面なら "down" を書くと、「今後の見通し」の根拠になります（どちらでもなければ書きません）
- lines、ranges、advice は、必要なものだけでかまいません。計算できない考え方だけの手法は、advice に確かめることを書いてください。

## 使える値と関数（1日ごとの株価で計算します）
{GUIDE}

## 例
```json
{EXAMPLE}
```

## 登録したい手法
{material.strip() or '（この下に手法の説明を書くか、本の写真などを添付します）'}
"""


def read(text: str) -> List[Technique]:
    """AIの答えやファイルの中身から手法を読む。前後に文章があってもよい。"""
    fenced = re.findall(r"```(?:json)?\s*(.*?)```", text, re.S)
    starts = [n for n in (text.find("{"), text.find("[")) if n >= 0]
    body = text[min(starts):max(text.rfind("}"), text.rfind("]")) + 1] if starts else ""
    error, found = "", []
    for parts in ([text], fenced, [body]):
        try:
            found = [json.loads(p) for p in parts if p.strip()]
        except (ValueError, RecursionError) as e:
            error = str(e)
            continue
        if found:
            break
    else:
        raise FormulaError(f"JSONとして読めませんでした（{error or '{ } が見つかりません'}）")
    items: List[dict] = []
    for data in found:
        if isinstance(data, dict) and "techniques" in data:
            data = data["techniques"]
        items += data if isinstance(data, list) else [data]
    if not items:
        raise FormulaError("手法が1つも入っていません")
    out = [Technique.from_dict(d) for d in items]
    return list({t.id: t for t in out}.values())


def check(t: Technique, data: Optional[ChartData], decimals: int) -> str:
    """登録の前に、表示中の銘柄で試した結果。"""
    if data is None or not len(data):
        return "式は正しく読めました。"
    r = run([t], data, decimals, track=False)
    parts = [f"{x.label} {x.price:,.{decimals}f}" for x in r.lines]
    parts += [f"{x.label} {x.low:,.{decimals}f}〜{x.high:,.{decimals}f}" for x in r.ranges]
    parts += [words for _name, words in r.advice]
    return "今のチャートでは：" + "、".join(parts) if parts else "式は正しく読めました。今のチャートでは、当てはまるものがありません。"


class Library:
    """最初から入っている手法と、読み込んだ手法、表示する手法の選択。1つのファイルに保存する。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.own: Dict[str, Technique] = {}
        self.chosen: List[str] = list(DEFAULT)
        self.broken = False
        try:
            self._load(json.loads(path.read_text(encoding="utf-8")))
        except FileNotFoundError:
            pass
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            self.broken = True

    def _load(self, data: dict) -> None:
        own = [Technique.from_dict(d) for d in data["techniques"]]
        chosen = [str(x) for x in data.get("chosen", [])]
        self.own, self.chosen = {t.id: t for t in own}, chosen

    def to_dict(self) -> dict:
        return {"format": FORMAT, "techniques": [t.to_dict() for t in self.own.values()], "chosen": self.chosen}

    def save(self) -> None:
        if self.broken:  # 読めなかったファイルは上書きせずに残す
            self.path.replace(self.path.with_suffix(".broken.json"))
            self.broken = False
        temp = self.path.with_suffix(".tmp")
        temp.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=1), encoding="utf-8")
        temp.replace(self.path)

    def all(self) -> List[Technique]:
        return [*BUILT_IN, *self.own.values()]

    def active(self) -> List[Technique]:
        return [t for t in self.all() if t.id in self.chosen]

    def choose(self, key: str, on: bool) -> None:
        self.chosen = [x for x in self.chosen if x != key] + [key] * on
        self.save()

    def add(self, items: Sequence[Technique]) -> None:
        """同じ名前の読み込んだ手法は、新しいほうに置き換える。足した手法は表示する。"""
        for t in items:
            self.own[t.id] = t
            if t.id not in self.chosen:
                self.chosen.append(t.id)
        self.save()

    def remove(self, key: str) -> None:
        self.own.pop(key, None)
        self.choose(key, False)

    def merge(self, data: dict) -> int:
        """記録ファイルから、まだない手法だけを足す。表示する手法の選択は変えない。"""
        new = [t for t in (Technique.from_dict(d) for d in data["techniques"]) if t.id not in self.own]
        for t in new:
            self.own[t.id] = t
        if new:
            self.save()
        return len(new)


# --- 最初から入っている手法 ---

def _built(key: str, category: int, name: str, summary: str, reading: str, caution: str, source: str = "",
           lines=(), ranges=(), advice=()) -> Technique:
    t = Technique.from_dict({
        "name": name, "category": CATEGORIES[category], "summary": summary, "reading": reading, "caution": caution,
        "source": source, "lines": [{"label": x[0], "price": x[1], "level": x[2] if len(x) > 2 else 2} for x in lines],
        "ranges": [{"label": a, "low": b, "high": c, "days": d} for a, b, c, d in ranges],
        "advice": [{"when": a, "text": b} for a, b in advice]})
    t.id = key
    return t


_WAVE = "(swing(1) - swing(3)) * (swing(2) - swing(3)) > 0"  # A、B、C が N字の形
_INSIDE = "(close - swing(2)) * (swing(1) - swing(2)) > 0"     # まだ波の始まりまで戻っていない

BUILT_IN = [
    _built("levels", 0, "何度も止められた価格",
           "過去1年の山と谷のうち、ほぼ同じ価格に3つ以上集まったところを節目と見る。",
           "上にある線は上げが止まりやすい価格、下にある線は下げが止まりやすい価格の候補です。終値で抜けると、上下の役割が入れ替わることがあります。",
           "山と谷は5日たってから分かるので、直近の動きは入りません。",
           "支持線・抵抗線",
           [("止められた価格（上1）", "resist(1)", 1), ("止められた価格（上2）", "resist(2)", 2),
            ("止められた価格（下1）", "support(1)", 1), ("止められた価格（下2）", "support(2)", 2)],
           advice=[("resist(1) - close < atr(14)", "上の節目 {resist(1)} まで、1日の平均の値幅より近づいています。抜けるか止まるかを見てから動く場面です。"),
                   ("close - support(1) < atr(14)", "下の節目 {support(1)} まで、1日の平均の値幅より近づいています。割ったときにどうするかを決めておきます。")]),
    _built("extremes", 0, "直近の高値と安値",
           "過去20日、60日、250日の最も高い値段と安い値段を節目と見る。",
           "終値で抜けると、その期間で買った人（売った人）のほとんどが利益（損）になります。",
           "抜けた直後に戻ることもよくあります。", "ドンチアン・チャネル",
           [(f"{n}日の{a}", f"{f}({s}, {n})", {20: 3, 60: 2, 250: 1}[n])
            for n in (20, 60, 250) for a, f, s in (("高値", "highest", "high"), ("安値", "lowest", "low"))]),
    _built("last_period", 0, "前の週と前の月の高値・安値",
           "多くの人が見る区切りの値段を節目と見る。",
           "前の週の高値を終値で超えると強い週、安値を割ると弱い週と見ます。",
           "大きく動いた週や月の後は、線が遠くなって役に立ちません。", "",
           [("前の週の高値", "week_high(1)", 3), ("前の週の安値", "week_low(1)", 3),
            ("前の月の高値", "month_high(1)", 2), ("前の月の安値", "month_low(1)", 2)]),
    _built("round", 0, "きりのよい価格",
           "500円や1,000円のような区切りには、注文が集まりやすいと見る。",
           "ほかの手法の線と重なっているときに重く見ます。", "この線だけでは、止まる理由として弱いです。", "",
           [("きりのよい価格（上）", "round_above(1)", 3), ("きりのよい価格（下）", "round_below(1)", 3)]),
    _built("volume", 0, "出来高の多い価格帯",
           "過去120日で売買が多かった値段には、そこで買った人や売った人が多く残っていると見る。",
           "株価が下から近づくと、やれやれの売りで重くなりやすい価格です。上から近づくと、支えになることがあります。",
           "1日の出来高を、その日の中ほどの値段に割り当てた概算です。為替には出来高がないので出ません。", "価格帯別出来高",
           [("出来高が最も多い価格帯", "volume_node(120, 1)", 2), ("出来高が2番目に多い価格帯", "volume_node(120, 2)", 3)]),
    _built("gap", 0, "埋まっていない窓",
           "前の日の値段との間にできたすき間（窓）は、後で埋まることがあると見る。",
           "線は、窓がちょうど埋まる価格です。", "埋まらないまま進むことも多くあります。", "窓埋め",
           [("上の窓が埋まる価格", "gap_above(1)"), ("下の窓が埋まる価格", "gap_below(1)")]),
    _built("averages", 0, "移動平均線の値段",
           "25日、75日、200日の平均の買値を、支えや壁になりやすい価格と見る。",
           "線が上向きで株価が上にあるときは支え、下向きで株価が下にあるときは壁と見ます。",
           "行ったり来たりの相場では、何度もまたいで役に立ちません。", "",
           [(f"{n}日線", f"avg(close, {n})", 1 if n == 200 else 2) for n in (25, 75, 200)]),
    _built("pivot", 0, "ピボット（次の日の目安）",
           "今日の高値、安値、終値の平均を中心に、次の日の上下の目安を出す。",
           "中心より上なら強い日、下なら弱い日と見ます。S1とR1の間に収まる日が多いとされます。",
           "次の日だけに使う目安です。大きな材料が出た日は当てになりません。", "ピボットポイント（標準の計算）",
           [("ピボット R2", "(high + low + close) / 3 + (high - low)", 3), ("ピボット R1", "2 * (high + low + close) / 3 - low", 3),
            ("ピボットの中心", "(high + low + close) / 3", 2),
            ("ピボット S1", "2 * (high + low + close) / 3 - high", 3),
            ("ピボット S2", "(high + low + close) / 3 - (high - low)", 3)]),
    _built("zigzag", 0, "ジグザグの折り返し価格",
           "一般的なジグザグの決まりで山と谷を決め、直近の山と谷の価格を節目と見る。山は、そこから5%以上安い安値が出たときに決まり、谷は5%以上高い高値が出たときに決まる。それまでに、より高い高値（安い安値）が出れば、頂点はそちらへ移る。",
           "チャートのジグザグ（指標）の山と谷と同じ価格です。山はその足の高値、谷はその足の安値を頂点にします。直近の山を終値で超えれば上げの波が続き、直近の谷を割れば下げの波が続くと見ます。山と谷が順に切り上がっていれば上げ、切り下がっていれば下げの流れです。",
           "最後の山（谷）は、まだ折り返しが決まっていないので線になりません。チャートでは点線で描きます。もみ合いの相場では、折り返しがなかなか決まりません。この手法を選ぶと、チャートにジグザグも描きます。指標のジグザグの値幅を5%以外にすると、この手法の線とは位置がずれます。",
           "ジグザグ（ZigZag、StockCharts の定義。高値と安値を使い、初期値5%）、ダウ理論の高値と安値",
           [("1つ前の折り返し", "swing(1)", 1), ("2つ前の折り返し", "swing(2)", 1),
            ("3つ前の折り返し", "swing(3)", 2), ("4つ前の折り返し", "swing(4)", 3)],
           advice=[("swing(1) > swing(3) and swing(2) > swing(4) and swing(1) > swing(2)",
                    "ジグザグの山と谷が切り上がっています（山 {swing(3)} → {swing(1)}、谷 {swing(4)} → {swing(2)}）。上げの波の形です。"),
                   ("swing(1) < swing(3) and swing(2) < swing(4) and swing(1) < swing(2)",
                    "ジグザグの山と谷が切り下がっています（谷 {swing(3)} → {swing(1)}、山 {swing(4)} → {swing(2)}）。下げの波の形です。")]),
    _built("fibonacci", 0, "フィボナッチの戻り",
           "直前の波の38.2%、50%、61.8%を戻したところで、止まりやすいと見る。",
           "浅い戻り（38.2%）で止まれば元の流れが強く、61.8%を超えて戻ると流れが変わった疑いが出ます。",
           "波の始まりまで全部戻した後は出ません。どの波で測るかで線が変わります。ここでは、ジグザグ（5%）の山と谷を波の折り返しとしています。", "フィボナッチ・リトレースメント",
           [(f"{p}%戻し", f"swing(1) + (swing(2) - swing(1)) * {float(p) / 100:.3f} if {_INSIDE} else none",
             3 if p == "38.2" else 2) for p in ("38.2", "50", "61.8")]),
    _built("wave", 0, "一目均衡表の値幅観測",
           "N字の3つの折り返し（A、B、C）の幅から、次の波が届く値段を計算する。",
           "N計算値は前の波と同じ幅、E計算値は前の波の倍の幅まで進む見方です。複数の値が近くに集まるところを重く見ます。",
           "N字の形ができていないときは出ません。どの波で測るかで値が変わります。", "一目均衡表（細田悟一）の値幅観測論",
           [("N計算値", f"swing(1) + swing(2) - swing(3) if {_WAVE} else none", 2),
            ("V計算値", f"2 * swing(2) - swing(1) if {_WAVE} else none", 3),
            ("E計算値", f"2 * swing(2) - swing(3) if {_WAVE} else none", 2),
            ("NT計算値", f"2 * swing(1) - swing(3) if {_WAVE} else none", 3)]),
    _built("history", 1, "過去の値動きの分布",
           "過去500日で、5日後と20日後に何%動いていたかを並べ、両端の1割ずつを除いた範囲を出す。",
           "過去と同じように動くなら、10回に8回ほど入る範囲です。下に出る実際の割合が8割から離れているときは、値動きの大きさが変わっています。",
           "急に荒れた相場では、範囲が狭すぎます。", "",
           ranges=[(f"過去の{d}日間の動き", f"close * (1 + change_quantile({d}, 0.1, 500))",
                    f"close * (1 + change_quantile({d}, 0.9, 500))", d) for d in (5, 20)]),
    _built("atr", 1, "1日の平均の値幅（ATR）",
           "最近14日の平均の値幅を、次の日に動く幅の目安にする。",
           "損を止める価格を決めるとき、この範囲の内側に置くと、ふだんの揺れで引っかかりやすくなります。",
           "上下どちらへ動くかは分かりません。", "ATR（ワイルダー）",
           ranges=[("平均の値幅の範囲", "close - atr(14)", "close + atr(14)", 1)]),
    _built("volatility", 1, "値動きの荒さからの範囲",
           "最近20日の1日ごとの変化率のばらつきから、5日後の範囲を計算する。",
           "値動きが正規分布なら、約68%が入る範囲です。最近の荒さに合わせて広がったり狭まったりします。",
           "実際の株価は、正規分布より大きく動く日が多くあります。", "ヒストリカル・ボラティリティ",
           ranges=[("標準偏差1つ分", "close * (1 - volatility(20) * sqrt(5))", "close * (1 + volatility(20) * sqrt(5))", 5)]),
    _built("bollinger", 1, "ボリンジャーバンド",
           "20日の平均から標準偏差2つ分だけ離れたところまでを、ふだんの範囲と見る。",
           "範囲が狭くなった後は、大きく動きやすいと見ます。外へ出たまま進むこともあります。",
           "外へ出たから戻る、とは限りません。", "ジョン・ボリンジャー",
           ranges=[("平均から標準偏差2つ分", "avg(close, 20) - 2 * stdev(close, 20)", "avg(close, 20) + 2 * stdev(close, 20)", 1)],
           advice=[("close > avg(close, 20) + 2 * stdev(close, 20)", "終値が上の端 {avg(close, 20) + 2 * stdev(close, 20)} を超えています。勢いが続くか、戻るかの分かれ目です。"),
                   ("close < avg(close, 20) - 2 * stdev(close, 20)", "終値が下の端 {avg(close, 20) - 2 * stdev(close, 20)} を割っています。下げが続くか、戻るかの分かれ目です。")]),
    _built("stall", 1, "停滞の範囲",
           "停滞（もみ合い）の間は、上限と下限の間にいると見る。",
           "終値が抜けるまでは、上限の近くで買わず、下限の近くで売らないのが基本です。",
           "停滞していないときは出ません。抜けた後に戻ることもあります。", "",
           ranges=[("停滞の上限と下限", "stall_low()", "stall_high()", 5)]),
    _built("rsi", 2, "買われすぎ・売られすぎ（RSI）",
           "最近14日の上げと下げの割合から、行きすぎを見る。",
           "70以上は買われすぎ、30以下は売られすぎと見ます。", "強い上げや下げの途中では、行きすぎのまま進みます。", "RSI（ワイルダー）",
           advice=[("rsi(14) >= 70", "RSIが{rsi(14)}で、買われすぎの水準です。新しく買うなら、下がったときにやめる価格を先に決めます。"),
                   ("rsi(14) <= 30", "RSIが{rsi(14)}で、売られすぎの水準です。売りを持っているなら、買い戻す合図を確かめます。")]),
    _built("trend", 2, "移動平均線の並び",
           "5日線、25日線、75日線の並びから、流れの向きを見る。",
           "短い順に上から並ぶと上げの流れ、下から並ぶと下げの流れです。", "流れの変わり目では、並びが遅れて変わります。", "グランビルの考え方",
           advice=[("avg(close, 5) > avg(close, 25) and avg(close, 25) > avg(close, 75)", "5日線、25日線、75日線が上から順に並び、上げの流れです。"),
                   ("avg(close, 5) < avg(close, 25) and avg(close, 25) < avg(close, 75)", "5日線、25日線、75日線が下から順に並び、下げの流れです。"),
                   ("abs(close / avg(close, 25) - 1) >= 0.1", "終値が25日線から {close / avg(close, 25) - 1:%} 離れています。離れすぎると、線に近づく動きが出やすくなります。")]),
]
DEFAULT = ("levels", "history")


# --- 今後の見通しの根拠 ---

MINE = "登録した手法"   # 見通しの根拠にするときの分類
_UP_WORDS = ("上昇", "上向き", "上がりやすい", "上げやすい", "反発", "下げ止ま", "押し目買い", "買い場", "買いのサイン", "強気")
_DOWN_WORDS = ("下落", "下向き", "下がりやすい", "下げやすい", "反落", "上げ止ま", "頭打ち", "戻り売り", "売り場", "売りのサイン", "弱気")
_SIDE = {"up": 1, "down": -1, "上": 1, "下": -1}
_LINE_SCORE = {1: 80, 2: 65, 3: 50}


def _side(item: dict, words: str) -> int:
    """助言が上向きか下向きか。direction があればそれを使い、なければ文の言葉から読む。分からなければ 0。"""
    given = item.get("direction")
    if isinstance(given, str) and given.strip() in _SIDE:
        return _SIDE[given.strip()]
    up, down = any(w in words for w in _UP_WORDS), any(w in words for w in _DOWN_WORDS)
    return 1 if up and not down else -1 if down and not up else 0


def findings(techniques: Sequence[Technique], data: ChartData) -> List:
    """読み込んだ手法を、見通しの根拠（analysis.Finding）にする。最後の足の時点だけを使う。

    - 節目の線：終値で抜けたら抜けた向き。抜けていなければ、1日の平均の値幅より近い線を、止められやすい側と見る。
    - 予想レンジ：範囲の真ん中が今の値段よりはっきり上か下か。
    - 助言：出ている日だけ。文から上向きか下向きかが分かるもの（または direction を書いたもの）。
    1つの手法から、線・レンジ・助言のそれぞれで、いちばん強い根拠を1つずつ出す。
    """
    from .analysis import Finding  # analysis は重いので、使うときに読む

    out: List = []
    if len(data) < 2:
        return out
    market = Market(data)
    close, before = float(data.close[-1]), float(data.close[-2])
    size = float((data.high[-14:] - data.low[-14:]).mean())
    if not size > 0:
        return out
    last = len(data) - 1
    for t in techniques:
        best = None
        for x in t.lines:
            p = evaluate(x["price"], market)
            if not p > 0:
                continue
            level = x.get("level", 2)
            mark = [[(max(0, last - 20), p), (last, p)]]
            if before < p <= close or before > p >= close:
                side = 1 if close >= p else -1
                score = _LINE_SCORE[level] + 10
                why = f"終値が{x['label']} {p:,.5g} を{'上に抜けた' if side > 0 else '下に割った'}"
                near = False
            elif abs(p - close) < size:
                side = -1 if p > close else 1
                score = int(_LINE_SCORE[level] * (1 - 0.5 * abs(p - close) / size))
                why = f"{'上' if p > close else '下'}の{x['label']} {p:,.5g} が近く、" \
                      f"{'上げが止まりやすい' if p > close else '下げが止まりやすい'}"
                near = True
            else:
                continue
            if best is None or score > best[0]:
                best = (score, side, why, near, mark)
        if best:
            score, side, why, near, mark = best
            out.append(Finding(MINE, f"{t.name}（節目）", score, side, why + "。",
                               "終値が線の向こう側で続くかを確認。", [], mark))
            out[-1].near = near
        best = None
        for x in t.ranges:
            a, b = evaluate(x["low"], market), evaluate(x["high"], market)
            if not (a == a and b == b) or max(a, b) <= 0 or a == b:
                continue
            low, high = min(a, b), max(a, b)
            lean = ((low + high) / 2 - close) / ((high - low) / 2)
            side = 1 if lean > 0.2 else -1 if lean < -0.2 else 0
            score = int(min(80, 50 + 40 * abs(lean))) if side else 50
            why = (f"{x['days']}日後の範囲 {low:,.5g}〜{high:,.5g} は、"
                   + ("今より上に寄っている" if side > 0 else "今より下に寄っている" if side < 0 else "今の値段を中心にしている"))
            if best is None or score > best[0]:
                best = (score, side, why, x["days"] <= 5)
        if best:
            score, side, why, near = best
            out.append(Finding(MINE, f"{t.name}（予想レンジ）", score, side, why + "。", "範囲の端に近づいたときの動きを確認。"))
            out[-1].near = near
        for x in t.advice:
            when = evaluate(x["when"], market)
            words = fill(x["text"], market, 2 if close < 1000 else 0) if when == when and when else None
            side = _side(x, words or "")
            if words and side:
                short = words.split("。")[0]
                out.append(Finding(MINE, f"{t.name}（助言）", 60, side,
                                   (short if len(short) <= 60 else short[:59] + "…") + "。", "助言の条件が続くかを確認。"))
                out[-1].near = True
                break
    return out


def signature(techniques: Sequence[Technique]) -> str:
    """手法の中身を表す文字。中身が変われば変わる。"""
    return json.dumps([t.to_dict() for t in techniques], ensure_ascii=False, sort_keys=True)
