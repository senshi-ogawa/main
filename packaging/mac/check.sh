#!/bin/bash
# 作ったインストーラーを実際に入れて、動かす。GitHub の Mac で使う（自分の Mac では動かさない）。
set -uo pipefail
if [ -z "${GITHUB_ACTIONS:-}" ]; then echo "GitHub の Mac 専用です"; exit 1; fi
cd "$(dirname "$0")/../.."
out="$PWD/check-mac"; mkdir -p "$out"
app=/Applications/CAST.app
data="$HOME/Library/Application Support/KabuTrainer"
need() { if [ "$1" -eq 0 ]; then echo "OK: $2"; else echo "だめ: $2"; screencapture -x "$out/failed.png"; exit 1; fi; }
running() { pgrep -f "^$app/Contents/MacOS/KabuTrainer$" >/dev/null; }
wait_for() { for _ in $(seq 60); do "$@" && return 0; sleep 1; done; return 1; }

# 前からある記録と、ホームの起動用アプリが、そのまま残るか
mkdir -p "$data" "$HOME/Applications/CAST.app/Contents"
echo x > "$data/mark.txt"; echo x > "$HOME/Applications/CAST.app/Contents/mark.txt"

sudo installer -pkg dist/CAST-Setup.pkg -target /; need $? "インストーラーが最後まで進む"
test -d "$app"; need $? "「アプリケーション」に CAST が入る"
codesign --verify --deep --strict "$app"; need $? "入った CAST が壊れていない"
wait_for running; need $? "入れ終わると CAST が開く"
wait_for test -f "$data/prices.sqlite3"; need $? "利用者のデータは別のフォルダに作る"
sleep 8; running; need $? "開いたまま動いている"
screencapture -x "$out/first-start.png" || true
osascript -e 'tell application id "io.github.senshi-ogawa.kabutrainer" to quit' || true
sleep 3; pkill -f "^$app/Contents/MacOS/" || true

"$app/Contents/MacOS/KabuTrainer" selfcheck "$out/self"; code=$?
cat "$out/self/result.txt"
need $code "練習と、裏の集計が動く"

# 株価の取得。Yahoo 側に断られることがあるので、失敗しても止めない。取得した株価は確認結果に入れない
"$app/Contents/MacOS/KabuTrainerWorker" --db "$RUNNER_TEMP/net.sqlite3" update --symbols "7203.T,USDJPY=X" --hourly 2>&1 | tail -5
echo "株価の取得の終了コード: ${PIPESTATUS[0]}"

touch "$app/Contents/Resources/old.txt"
sudo installer -pkg dist/CAST-Setup.pkg -target /; need $? "上書きで入れ直せる"
test ! -e "$app/Contents/Resources/old.txt"; need $? "前の版の部品が残らない"
test -f "$data/mark.txt" && test -f "$HOME/Applications/CAST.app/Contents/mark.txt"; need $? "記録と、ホームの起動用アプリが残る"

# 説明どおり macOS 14 から動くか（部品が求める版の、いちばん新しいもの）
newest=$(find "$app" -type f \( -name '*.so' -o -name '*.dylib' -o -perm +111 \) -print0 \
  | xargs -0 -n1 otool -arch arm64 -l 2>/dev/null | awk '/minos/{print $2}' | sort -V | tail -1)
echo "部品が求める macOS: $newest"
[ -n "$newest" ] && [ "$(printf '%s\n14.0\n' "$newest" | sort -V | tail -1)" = 14.0 ]; need $? "macOS 14 から動く部品だけを使っている"
