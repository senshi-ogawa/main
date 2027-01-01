@echo off
rem Start file for Windows. Double-click in Explorer.
rem Blocks in parentheses are avoided: cmd can misread Japanese text inside them.
chcp 65001 >nul
cd /d "%~dp0"
set "PYTHONUTF8=1"

py -3 -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul
if not errorlevel 1 goto use_py
python -c "import sys; sys.exit(sys.version_info < (3, 9))" >nul 2>nul
if not errorlevel 1 goto use_python

echo Python 3.9 以上が見つかりません。
echo https://www.python.org/downloads/ からインストールしてから、もう一度起動してください。
echo インストール時は「Add python.exe to PATH」にチェックを入れてください。
goto failed

:use_py
py -3 bootstrap.py %*
if %errorlevel% neq 0 goto failed
exit /b 0

:use_python
python bootstrap.py %*
if %errorlevel% neq 0 goto failed
exit /b 0

:failed
echo.
pause
exit /b 1
