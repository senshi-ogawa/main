# PyInstaller の設定。画面用と裏の処理用の2つの exe を、同じフォルダにまとめる。
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

here = Path(SPECPATH)
root = here.parents[1]
datas = [(str(root / "kabutrainer" / "pattern_stats.json"), "kabutrainer"),
         (str(root / "kabutrainer" / "assets" / "app_icon.png"), "kabutrainer/assets")]
binaries, hidden = [], collect_submodules("kabutrainer") + ["selfcheck", "xlrd", "openpyxl"]
for name in ("yfinance", "curl_cffi", "certifi", "tzdata"):
    d, b, h = collect_all(name)
    datas += d
    binaries += b
    hidden += h

a = Analysis([str(here / "app.py")], pathex=[str(root), str(here)], datas=datas, binaries=binaries,
             hiddenimports=hidden, excludes=["tkinter", "matplotlib", "IPython", "pytest"])
pyz = PYZ(a.pure)
options = [("X utf8_mode=1", None, "OPTION")]  # 文字の扱いを Mac とそろえる
icon = str(here / "app.ico")
window = EXE(pyz, a.scripts, options, exclude_binaries=True, name="KabuTrainer", console=False, icon=icon, upx=False)
worker = EXE(pyz, a.scripts, options, exclude_binaries=True, name="KabuTrainerWorker", console=True, icon=icon, upx=False)
COLLECT(window, worker, a.binaries, a.datas, name="KabuTrainer", upx=False)
