#!/bin/bash
# CAST.app を組み立てて、ダブルクリックで入る dist/CAST-Setup.pkg を作る。APP_VERSION で版を渡す。
set -euo pipefail
cd "$(dirname "$0")/../.."
export APP_VERSION="${APP_VERSION:-0.0.0}"
work=build/mac
rm -rf "$work" dist/CAST.app dist/KabuTrainer dist/CAST-Setup.pkg
mkdir -p "$work/root"
pyinstaller --noconfirm --workpath "$work/pyinstaller" packaging/mac/kabutrainer.spec
codesign --verify --deep --strict dist/CAST.app
ditto dist/CAST.app "$work/root/CAST.app"

# 別の場所にある同じアプリを探して、そちらへ入れてしまわないようにする。古い版でも上書きできるようにする
pkgbuild --analyze --root "$work/root" "$work/parts.plist"
plutil -replace 0.BundleIsRelocatable -bool NO "$work/parts.plist"
plutil -replace 0.BundleIsVersionChecked -bool NO "$work/parts.plist"
pkgbuild --root "$work/root" --component-plist "$work/parts.plist" --scripts packaging/mac/scripts \
  --identifier io.github.senshi-ogawa.kabutrainer --version "$APP_VERSION" \
  --install-location /Applications "$work/CAST-app.pkg"
productbuild --distribution packaging/mac/distribution.xml --package-path "$work" dist/CAST-Setup.pkg
ls -l dist/CAST-Setup.pkg
shasum -a 256 dist/CAST-Setup.pkg
