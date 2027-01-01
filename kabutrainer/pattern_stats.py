"""「分析」で出る手法が、過去にどれくらい当たったかを集計する。

全銘柄の過去から範囲を無作為に選んで「分析」にかけ、その後の値動きを数える。
アプリの約定と同じく、範囲の最後の日の翌日の始値で入ったとして、5日後と20日後の終値までを見る。
株は何もなくても上がりやすい時期があるので、手法が出たかどうかに関係なく選んだ範囲全体
（「いつも」）と比べる。同じ月の銘柄は似た動きをするため、差の誤差は月ごとにまとめて見積もる。
"""
from __future__ import annotations

import json
import multiprocessing
import os
import random
import threading
import zlib
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import numpy as np

from .analysis import ANALYSIS_VERSION, DOWN, FLAT, UP, Finding, analyze
from .chart_data import ChartData
from .data.store import PriceStore

HORIZONS = (5, 20)
WIDTHS = (30, 60, 120)   # 調べる範囲の本数
WARM_UP = 250            # 長い指標が計算できるまでの本数
PER_SYMBOL = 40
MIN_COUNT = 300          # これより少ない手法は成績を出さない
CLEAR = 3.0              # 差が誤差のこの倍数を超えたら「はっきりした差」。70種類も比べると2倍は偶然でも出る
BUNDLED = Path(__file__).with_name("pattern_stats.json")
FILE_NAME = "pattern_stats.json"


def key(finding: Finding) -> str:
    return f"{finding.name}|{finding.direction}"


@dataclass
class Stat:
    """1つの手法の、ある日数後の成績。割合は 0〜1。"""
    count: int
    up: float
    down: float
    median: float             # 値動きの中央値
    base_up: float            # いつもの割合
    base_down: float
    error: float              # 当たった割合といつもとの差の標準誤差

    def hit(self, direction: int) -> float:
        return self.down if direction == DOWN else self.up

    def base(self, direction: int) -> float:
        return self.base_down if direction == DOWN else self.base_up

    def verdict(self, direction: int) -> str:
        gap = self.hit(direction) - self.base(direction)
        if abs(gap) < CLEAR * self.error:
            return "いつもとの差は誤差の範囲です"
        return "いつもより当たりやすい結果でした" if gap > 0 else "いつもより当たりにくい結果でした"


def sample_symbol(db: str, symbol: str, per_symbol: int) -> List[tuple]:
    """1銘柄から範囲を選んで調べる。(月, 5日後と20日後の値動き, 出た手法) の一覧を返す。"""
    with PriceStore(db) as store:
        data = ChartData.from_bars(store.bars(symbol))
    last_start = len(data) - max(HORIZONS) - 1
    if last_start <= WARM_UP:
        return []
    rng = random.Random(zlib.crc32(symbol.encode()))
    ends = rng.sample(range(WARM_UP, last_start), min(per_symbol, last_start - WARM_UP))
    out = []
    for n, end in enumerate(ends):
        entry = float(data.open[end + 1])
        if entry <= 0:
            continue
        moves = tuple(float(data.close[end + h]) / entry - 1 for h in HORIZONS)
        if not all(np.isfinite(moves)):
            continue
        # 計算を軽くするため、指標に必要な分だけを切り出して渡す
        start = max(0, end - 400)
        part = ChartData(data.dates[start:end + 1], *(getattr(data, k)[start:end + 1]
                                                     for k in ("open", "high", "low", "close", "volume")))
        last = len(part) - 1
        found = analyze(part, last - WIDTHS[n % len(WIDTHS)] + 1, last).findings
        date = data.dates[end]
        out.append((date.year * 12 + date.month, moves, sorted({key(f) for f in found})))
    return out


def _watch_parent() -> None:
    """集計を途中で止められたとき、手分けしているプロセスが残らないようにする。"""
    parent = multiprocessing.parent_process()
    if parent is not None:
        threading.Thread(target=lambda: (parent.join(), os._exit(1)), daemon=True).start()


def _sample(args: Tuple[str, str, int]) -> List[tuple]:
    return sample_symbol(*args)


def tally(samples: List[tuple]) -> dict:
    """範囲ごとの結果を、手法ごとの成績にまとめる。"""
    months = np.array([s[0] for s in samples])
    moves = np.array([s[1] for s in samples], dtype=float)
    where: Dict[str, List[int]] = {}
    for n, (_, _, names) in enumerate(samples):
        for name in names:
            where.setdefault(name, []).append(n)
    patterns = {}
    for name, rows in sorted(where.items()):
        if len(rows) < MIN_COUNT:
            continue
        idx = np.array(rows)
        direction = int(name.rsplit("|", 1)[1])
        results = []
        for h in range(len(HORIZONS)):
            sign = DOWN if direction == DOWN else UP
            hit_all = (sign * moves[:, h] > 0).astype(float)
            gap = hit_all[idx] - hit_all.mean()
            centered = gap - gap.mean()
            _, group = np.unique(months[idx], return_inverse=True)
            sums = np.bincount(group, weights=centered)
            error = float(np.sqrt((sums ** 2).sum())) / len(idx)
            m = moves[idx, h]
            results.append([round(float(v), 4) for v in
                            ((m > 0).mean(), (m < 0).mean(), np.median(m), error)])
        patterns[name] = {"count": len(idx), "results": results}
    base = [[round(float(v), 4) for v in ((moves[:, h] > 0).mean(), (moves[:, h] < 0).mean(),
                                         np.median(moves[:, h]))] for h in range(len(HORIZONS))]
    return {"version": ANALYSIS_VERSION, "horizons": list(HORIZONS), "samples": len(samples),
            "base": base, "patterns": patterns}


def build(db: Path, progress: Callable[[str], None] = lambda _: None,
          per_symbol: int = PER_SYMBOL, limit: Optional[int] = None,
          workers: Optional[int] = None,
          counted: Callable[[int, int], None] = lambda done, total: None) -> dict:
    with PriceStore(db) as store:
        symbols = [s.symbol for s in store.symbols() if s.kind == "stock"][:limit]
        latest = store.latest_date()
    samples: List[tuple] = []
    jobs = [(str(db), s, per_symbol) for s in symbols]
    if workers == 1:
        results = map(_sample, jobs)
        pool = None
    else:
        pool = ProcessPoolExecutor(workers or min(61, max(1, (os.cpu_count() or 2) - 1)),
                                   initializer=_watch_parent)
        results = pool.map(_sample, jobs, chunksize=8)
    try:
        for n, got in enumerate(results, 1):
            samples += got
            if n % 20 == 0 or n == len(jobs):
                counted(n, len(jobs))
            if n % 100 == 0 or n == len(jobs):
                progress(f"手法の成績を集計中 {n:,}/{len(jobs):,}銘柄")
    finally:
        if pool:
            pool.shutdown(cancel_futures=True)
    if not samples:
        raise ValueError("集計できる株価データがありません。先に株価データを更新してください。")
    return {**tally(samples), "symbols": len(symbols), "latest": latest.isoformat() if latest else ""}


def save(data: dict, path: Path) -> None:
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=0), encoding="utf-8")
    temp.replace(path)


class PatternStats:
    def __init__(self, data: dict) -> None:
        self.data = data

    @classmethod
    def load(cls, folder: Path) -> Optional["PatternStats"]:
        """自分で集計したものを優先し、なければアプリに付いてくるものを使う。"""
        for path in (folder / FILE_NAME, BUNDLED):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if data["version"] == ANALYSIS_VERSION and data["horizons"] == list(HORIZONS):
                    return cls(data)
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return None

    def get(self, finding: Finding, horizon: int = 20) -> Optional[Stat]:
        row = self.data["patterns"].get(key(finding))
        if row is None:
            return None
        h = HORIZONS.index(horizon)
        up, down, median, error = row["results"][h]
        base = self.data["base"][h]
        return Stat(row["count"], up, down, median, base[0], base[1], error)

    def sentence(self, finding: Finding) -> str:
        if self.get(finding) is None:
            return f"過去の成績：出た回数が{MIN_COUNT}回に満たないため、出していません。"
        d = finding.direction
        word = "下がって" if d == DOWN else "上がって"
        parts = []
        for h in HORIZONS:
            s = self.get(finding, h)
            parts.append(f"{h}日後に{word}いた割合 {s.hit(d):.0%}（いつもは{s.base(d):.0%}）")
        s = self.get(finding)
        text = f"過去の成績（{s.count:,}回）：" + "、".join(parts)
        if d == FLAT:
            return text + f"。20日後の値動きの中央値は{s.median:+.1%}。"
        return text + f"。20日後は、{s.verdict(d)}。"

    @property
    def note(self) -> str:
        return (f"過去の成績は、今ある{self.data['symbols']:,}銘柄の過去から選んだ{self.data['samples']:,}か所の集計です"
                f"（{self.data['latest'].replace('-', '/')}まで）。上場廃止の銘柄は含まず、手数料も引いていません。")
