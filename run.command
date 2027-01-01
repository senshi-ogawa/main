#!/bin/bash
# Mac用の起動ファイル。Finderでダブルクリックすると起動する。
# うまくいったときはそのまま終わり、失敗したときだけ画面を残す。
cd "$(dirname "$0")" || exit 1

# Finderから開いたときに、Homebrewやpython.orgのPythonが見つからないことがあるので足しておく
PATH="$PATH:/opt/homebrew/bin:/usr/local/bin"
for d in /Library/Frameworks/Python.framework/Versions/3.*/bin; do
  [ -d "$d" ] && PATH="$PATH:$d"
done
export PATH

PY=""
for c in python3 python3.14 python3.13 python3.12 python3.11 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then
    PY="$c"; break
  fi
done

if [ -z "$PY" ]; then
  echo "Python 3.9 以上が見つかりません。"
  echo "https://www.python.org/downloads/ からインストールしてから、もう一度起動してください。"
  code=1
else
  "$PY" bootstrap.py "$@"
  code=$?
fi

if [ "$code" -ne 0 ]; then
  echo
  read -r -p "Enterキーで閉じます" _
fi
exit "$code"
