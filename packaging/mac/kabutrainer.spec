# PyInstaller の設定（Mac）。画面用と裏の処理用の2つのプログラムを、1つの CAST.app にまとめる。
# 入口 (app.py) と組み立て後の確認 (selfcheck.py) は、Windows 版と同じものを使う。
import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_submodules

root = Path(SPECPATH).parents[1]
entry = root / "packaging" / "windows"
version = os.environ.get("APP_VERSION", "0.0.0")
datas = [(str(root / "kabutrainer" / "pattern_stats.json"), "kabutrainer"),
         (str(root / "kabutrainer" / "assets" / "app_icon.png"), "kabutrainer/assets")]
binaries, hidden = [], collect_submodules("kabutrainer") + ["selfcheck", "xlrd", "openpyxl"]
for name in ("yfinance", "curl_cffi", "certifi", "tzdata"):
    d, b, h = collect_all(name)
    datas += d
    binaries += b
    hidden += h

a = Analysis([str(entry / "app.py")], pathex=[str(root), str(entry)], datas=datas, binaries=binaries,
             hiddenimports=hidden, excludes=["tkinter", "matplotlib", "IPython", "pytest"])
pyz = PYZ(a.pure)
options = [("X utf8_mode=1", None, "OPTION")]
window = EXE(pyz, a.scripts, options, exclude_binaries=True, name="KabuTrainer", console=False, upx=False)
worker = EXE(pyz, a.scripts, options, exclude_binaries=True, name="KabuTrainerWorker", console=True, upx=False)
files = COLLECT(window, worker, a.binaries, a.datas, name="KabuTrainer", upx=False)
BUNDLE(files, name="CAST.app", icon=str(root / "kabutrainer" / "assets" / "AppIcon.icns"),
       bundle_identifier="io.github.senshi-ogawa.kabutrainer", version=version,
       info_plist={
           "CFBundleExecutable": "KabuTrainer",
           "CFBundleName": "CAST",
           "CFBundleDisplayName": "CAST",
           "CFBundleVersion": version,
           "CFBundleDevelopmentRegion": "ja",
           "CFBundleLocalizations": ["ja"],
           "LSBackgroundOnly": False,
           "LSMinimumSystemVersion": "15.0",
           "NSHighResolutionCapable": True,
           "NSDocumentsFolderUsageDescription": "練習を「書類」の中の「株取引の練習」に保存し、続きを開くために使います。",
       })
