"""起動の下準備（Mac・Windows共通）。run.command / run.bat から呼ばれる。

1. git で入れた場合は最新版を取り込む
2. アプリ専用の Python 環境を、株価データと同じフォルダに用意する
3. requirements.txt が変わったときだけ部品を入れ直す
4. Mac では、ターミナルを出さずに開く起動用アプリ（~/Applications/株取引練習アプリ.app）を用意する
5. アプリを起動する

--gui は、その起動用アプリから動かしたとき。文字は記録ファイルに行くので、時間のかかる準備は通知で知らせる。

標準ライブラリだけで動くようにしてある。

Python 環境をこのフォルダの中 (.venv) に置かないのは、Mac の「書類」を iCloud で
同期していると . で始まるフォルダの中身に「非表示」の印が付き、Qt が自分の部品を
見つけられずに起動できなくなるため。
"""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from kabutrainer import mac_app
from kabutrainer.paths import data_dir

ROOT = Path(__file__).resolve().parent
VENV = data_dir() / "venv"
STAMP = data_dir() / "venv-stamp"
REQUIREMENTS = ROOT / "requirements.txt"
MIN_PYTHON = (3, 9)
LAUNCH_LOG = data_dir() / "launch.log"
GUI = False


def say(msg: str, notify: bool = False) -> None:
    print(msg, flush=True)
    if GUI and notify:
        mac_app.notify(msg)


def venv_python() -> Path:
    if sys.platform == "win32":
        return VENV / "Scripts" / "python.exe"
    return VENV / "bin" / "python"


def pull_latest() -> None:
    if not (ROOT / ".git").exists() or shutil.which("git") is None:
        return
    upstream = subprocess.run(["git", "rev-parse", "--abbrev-ref", "@{upstream}"], cwd=ROOT,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    if upstream.returncode != 0:  # まだ GitHub に送っていない作業中の版
        return
    say("最新版を確認しています…")
    r = subprocess.run(["git", "pull", "--ff-only"], cwd=ROOT)
    if r.returncode != 0:
        say("最新版を取り込めませんでした。今の版のまま起動します。")


def venv_works() -> bool:
    """元の Python を入れ替えたり消したりすると、作ってある環境は動かなくなる。"""
    try:
        return subprocess.run([str(venv_python()), "-c", "import sys"],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
    except OSError:
        return False


def ensure_venv() -> None:
    py = venv_python()
    if not venv_works():
        STAMP.unlink(missing_ok=True)  # 環境を作り直すときは部品も入れ直す
        say("初回の準備をしています（数分かかります）…", notify=True)
        subprocess.run([sys.executable, "-m", "venv", "--clear", str(VENV)], check=True)
    want = hashlib.sha256(REQUIREMENTS.read_bytes()).hexdigest()
    have = STAMP.read_text().strip() if STAMP.exists() else ""
    if want != have:
        say("必要な部品を入れています（少し時間がかかります）…", notify=True)
        subprocess.run([str(py), "-m", "pip", "install", "--upgrade", "pip"], check=True)
        subprocess.run([str(py), "-m", "pip", "install", "-r", str(REQUIREMENTS)], check=True)
        STAMP.write_text(want)


def ensure_mac_app() -> None:
    if sys.platform != "darwin":
        return
    try:
        created = mac_app.ensure(ROOT, sys.executable, LAUNCH_LOG)
    except OSError as e:  # 作れなくても、今回の起動はそのまま続ける
        say(f"起動用アプリを作れませんでした（{e}）")
        return
    if created and not GUI:
        say(f"ターミナルを出さずに開くアプリを作りました: {mac_app.app_path()}")
        subprocess.run(["/usr/bin/open", "-R", str(mac_app.app_path())], check=False)


def main() -> int:
    global GUI
    args = sys.argv[1:]
    if "--gui" in args:
        GUI = True
        args.remove("--gui")
    if sys.version_info < MIN_PYTHON:
        print(f"Python {MIN_PYTHON[0]}.{MIN_PYTHON[1]} 以上が必要です（今は {sys.version.split()[0]}）。"
              "https://www.python.org/downloads/ から新しい版を入れてください。")
        return 1
    before = Path(__file__).read_bytes()
    pull_latest()
    if Path(__file__).read_bytes() != before and not os.environ.get("KABU_BOOTSTRAP_RESTARTED"):
        # この準備の手順そのものが新しくなったときは、新しいほうで最初からやり直す
        os.environ["KABU_BOOTSTRAP_RESTARTED"] = "1"
        sys.stdout.flush()
        return subprocess.run([sys.executable, __file__, *sys.argv[1:]], cwd=ROOT).returncode
    ensure_mac_app()
    try:
        ensure_venv()
    except (subprocess.CalledProcessError, OSError) as e:
        say("準備に失敗しました。インターネット接続を確認して、もう一度起動してください。")
        say(f"（くわしい内容: {e}）")
        return 1
    code = subprocess.run([str(venv_python()), "-m", "kabutrainer", *args], cwd=ROOT).returncode
    if code:
        say("アプリが途中で止まりました。" + ("" if GUI else "上に出ている文章を、そのままコピーして相談してください。"))
    return code


if __name__ == "__main__":
    sys.exit(main())
