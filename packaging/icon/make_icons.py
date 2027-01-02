"""icon.svg から、アプリで使うアイコンのファイルを作り直す（開発用。アプリの実行には要らない）。

    pip install cairosvg pillow
    python packaging/icon/make_icons.py

作るもの:
    kabutrainer/assets/app_icon.png   画面のアイコン（Dock・タスクバー・ウィンドウ）
    kabutrainer/assets/AppIcon.icns   Mac の起動用アプリのアイコン
    packaging/windows/app.ico         Windows のインストーラー・exe・ショートカット
"""
from __future__ import annotations

import io
from pathlib import Path

import cairosvg
from PIL import Image

here = Path(__file__).resolve().parent
root = here.parents[1]
png = cairosvg.svg2png(url=str(here / "icon.svg"), output_width=1024, output_height=1024)
full = Image.open(io.BytesIO(png)).convert("RGBA")  # Mac の決まりどおり、周りに余白がある

assets = root / "kabutrainer" / "assets"
assets.mkdir(exist_ok=True)
full.resize((512, 512), Image.LANCZOS).save(assets / "app_icon.png", optimize=True)
full.save(assets / "AppIcon.icns", sizes=[(16, 16), (32, 32), (64, 64), (128, 128), (256, 256), (512, 512), (1024, 1024)])

# Windows のアイコンは余白を小さくしたほうが、ほかのアプリと同じ大きさに見える
tight = full.crop((84, 84, 940, 940)).resize((256, 256), Image.LANCZOS)
tight.save(root / "packaging" / "windows" / "app.ico",
           sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
print("done")
