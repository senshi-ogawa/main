"""練習1回分を入れるファイル (.kabu) と、お気に入りの銘柄。画面 (Qt) には依存しない。

ファイルの中身は JSON で、取引の記録、描いた図形、指標、ルール、手数料、画面の配置などを持つ。
株価そのものは入れない。
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import re
from pathlib import Path
from typing import Iterable, List, NamedTuple, Optional

SUFFIX = ".kabu"
APP, FORMAT = "kabutrainer", 1
BACKUPS = 20
AUTO_NAME = re.compile(r" \d{4}-\d{2}-\d{2}( \(\d+\))?$")


class Info(NamedTuple):
    path: Path
    title: str      # 銘柄
    day: str        # 練習日
    saved_at: str


def default_folder() -> Path:
    return Path.home() / "Documents" / "株取引の練習"


def clean_name(text: str) -> str:
    """ファイル名に使えない文字を除く。Windows でも開ける名前にする。"""
    return re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", text).strip(" .")[:100]


def suggest_name(title: str, day: str, current: str = "") -> str:
    """保存するときの名前。利用者が付けた名前 (current) があれば、それを使い続ける。"""
    if current and not AUTO_NAME.search(current):
        return current
    return clean_name(f"{title} {day}")


def _write(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    temp.replace(path)


def write(path: Path, state: dict) -> None:
    _write(path, {"app": APP, "format": FORMAT, "saved_at": dt.datetime.now().isoformat(" ", "minutes"), **state})


def read(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("app") != APP:
        raise ValueError("このアプリで保存した練習のファイルではありません。")
    if data.get("format", 0) > FORMAT:
        raise ValueError("新しい版のアプリで作られたファイルです。アプリを更新してください。")
    return data


def listing(folder: Path, others: Iterable[str] = ()) -> List[Info]:
    """保存した練習。新しく保存したものから並べる。読めないファイルは出さない。"""
    paths = {p.resolve() for p in folder.glob("*" + SUFFIX)} | {Path(p).resolve() for p in others}
    out = []
    for path in paths:
        try:
            data = read(path)
            s = data.get("session") or {}
            out.append(Info(path, f"{s['code']} {s['name']}" if s else "―", s.get("current", "―"),
                            str(data.get("saved_at", ""))))
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            continue
    return sorted(out, key=lambda i: (i.saved_at, i.path.name), reverse=True)


def backup(folder: Path, state: dict) -> None:
    """入れ替える前の状態を残す。古いものから消し、BACKUPS 個までにする。"""
    write(folder / f"{dt.datetime.now():%Y%m%d-%H%M%S-%f}{SUFFIX}", state)
    for old in sorted(folder.glob("*" + SUFFIX))[:-BACKUPS]:
        old.unlink()


def _plain(value):
    """5 と 5.0 のように、読み書きで変わるだけの違いをなくす。"""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    return int(value) if isinstance(value, float) and value.is_integer() else value


def digest(content: dict) -> str:
    return hashlib.sha256(json.dumps(_plain(content), ensure_ascii=False, sort_keys=True).encode()).hexdigest()


class Favorites:
    """お気に入りの銘柄。練習のファイルに関係なく共通。"""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            self.symbols = [str(s) for s in json.loads(path.read_text(encoding="utf-8"))]
        except (OSError, ValueError, TypeError):
            self.symbols = []

    def __contains__(self, symbol: str) -> bool:
        return symbol in self.symbols

    def toggle(self, symbol: str) -> bool:
        """付いていれば外す。付いたら True。"""
        on = symbol not in self.symbols
        self.symbols = self.symbols + [symbol] if on else [s for s in self.symbols if s != symbol]
        _write(self.path, self.symbols)
        return on

    def merge(self, symbols: Optional[list]) -> None:
        new = [str(s) for s in symbols or [] if s not in self.symbols]
        if new:
            self.symbols += new
            _write(self.path, self.symbols)
