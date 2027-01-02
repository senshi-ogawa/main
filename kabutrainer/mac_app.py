"""Mac で、ターミナルを出さずに開く起動用アプリ（~/Applications/CAST.app）を用意する。

bootstrap.py から呼ばれる。標準ライブラリだけで動く。
起動用アプリの中身は、このフォルダの bootstrap.py を --gui 付きで動かすだけの小さな台本で、
ターミナルに出ていた文字は launch.log に書く。失敗したときは、理由を画面の小窓で知らせる。
"""
from __future__ import annotations

import os
import plistlib
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

APP_TITLE = "CAST"
OLD_TITLES = ("株取引練習アプリ",)  # 前の名前。同じ起動用アプリが二重に残らないように消す
BUNDLE_ID = "io.github.senshi-ogawa.kabutrainer.launcher"
ASSETS = Path(__file__).resolve().parent / "assets"

SCRIPT = r"""#!/bin/bash
# CAST の起動用（自動で作られたもの。run.command を開くと作り直される）
ROOT={root}
PY={python}
LOG={log}

alert() {{
  if [ -n "$KABU_NO_DIALOG" ]; then  # テストのときは窓を出さない
    echo "$1" >&2
    return
  fi
  /usr/bin/osascript - "$1" "$LOG" <<'OSA' >/dev/null 2>&1
on run argv
  set msg to item 1 of argv
  set logPath to item 2 of argv
  set r to display dialog msg with title "CAST" buttons {{"くわしい記録を開く", "閉じる"}} default button "閉じる" with icon caution
  if button returned of r is "くわしい記録を開く" then do shell script "/usr/bin/open -e " & quoted form of logPath
end run
OSA
}}

mkdir -p "$(dirname "$LOG")"
if [ ! -f "$ROOT/bootstrap.py" ]; then
  : > "$LOG"
  alert "アプリのフォルダが見つかりません。
$ROOT

フォルダを動かしたときは、動かした先の run.command を一度ダブルクリックしてください。この起動用アプリが作り直されます。"
  exit 1
fi

PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
for d in /Library/Frameworks/Python.framework/Versions/3.*/bin; do
  [ -d "$d" ] && PATH="$PATH:$d"
done
export PATH GIT_TERMINAL_PROMPT=0

if ! "$PY" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
  PY=""
  for c in python3 python3.14 python3.13 python3.12 python3.11 python; do
    if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
      PY="$c"; break
    fi
  done
fi
if [ -z "$PY" ]; then
  : > "$LOG"
  alert "Python 3.9 以上が見つかりません。
https://www.python.org/downloads/ からインストールしてから、もう一度開いてください。"
  exit 1
fi

cd "$ROOT" || exit 1
"$PY" bootstrap.py --gui "$@" > "$LOG" 2>&1
code=$?
if [ "$code" -ne 0 ]; then
  tail_text=$(grep -v '^PROGRESS ' "$LOG" | tail -n 6)
  alert "うまく開けませんでした。

$tail_text

「くわしい記録を開く」の文章をそのままコピーして相談してください。"
fi
exit "$code"
"""


def app_path() -> Path:
    return Path.home() / "Applications" / f"{APP_TITLE}.app"


def _plist() -> bytes:
    return plistlib.dumps({
        "CFBundleName": APP_TITLE,
        "CFBundleDisplayName": APP_TITLE,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundleExecutable": "launch",
        "CFBundleIconFile": "AppIcon",
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": "1.0",
        "CFBundleVersion": "1",
        "LSMinimumSystemVersion": "10.13",
        # 起動用アプリ自体は Dock に出さない（開いた練習の画面が、このアイコンで Dock に出る）
        "LSUIElement": True,
    })


def _write_if_changed(path: Path, data: bytes, mode: int | None = None) -> bool:
    if path.exists() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    if mode is not None:
        os.chmod(path, mode)
    return True


def remove_old(folder: Path) -> None:
    """前の名前で作った起動用アプリを消す。このアプリが作ったもの（同じ ID）だけを消す。"""
    for title in OLD_TITLES:
        old = folder / f"{title}.app"
        try:
            info = plistlib.loads((old / "Contents" / "Info.plist").read_bytes())
        except (OSError, plistlib.InvalidFileException, ValueError):
            continue
        if info.get("CFBundleIdentifier") == BUNDLE_ID:
            shutil.rmtree(old, ignore_errors=True)


def ensure(root: Path, python: str, log: Path, app: Path | None = None) -> bool:
    """起動用アプリを作るか、中身が変わっていれば作り直す。新しく作ったら True。"""
    app = app or app_path()
    remove_old(app.parent)
    created = not app.exists()
    script = SCRIPT.format(root=shlex.quote(str(root)), python=shlex.quote(python), log=shlex.quote(str(log)))
    contents = app / "Contents"
    changed = _write_if_changed(contents / "Info.plist", _plist())
    changed |= _write_if_changed(contents / "MacOS" / "launch", script.encode("utf-8"), 0o755)
    changed |= _write_if_changed(contents / "Resources" / "AppIcon.icns", (ASSETS / "AppIcon.icns").read_bytes())
    if changed and sys.platform == "darwin":
        os.utime(app)  # Finder にアイコンを読み直させる
        subprocess.run(["/usr/bin/touch", str(app)], check=False)
    return created


def notify(message: str) -> None:
    """ターミナルがないときの進み具合の知らせ（Mac の通知）。"""
    if sys.platform != "darwin":
        return
    subprocess.run(["/usr/bin/osascript", "-e", "on run argv",
                    "-e", f'display notification (item 1 of argv) with title "{APP_TITLE}"',
                    "-e", "end run", message],
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
