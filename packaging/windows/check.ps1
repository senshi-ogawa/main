# 作ったインストーラーを実際に入れて、動かして、消す。GitHub の Windows で使う。
$ErrorActionPreference = "Stop"
$out = Join-Path $PWD "check"
New-Item -ItemType Directory -Force $out | Out-Null
$app = "$env:LOCALAPPDATA\Programs\KabuTrainer"
$data = "$env:LOCALAPPDATA\KabuTrainer"
$menu = "$env:APPDATA\Microsoft\Windows\Start Menu\Programs\株取引練習アプリ"

function Need($ok, $what) { if (-not $ok) { throw "だめ: $what" } else { Write-Host "OK: $what" } }
function Registered {
    Get-ItemProperty "HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\*" | Where-Object DisplayName -like "株取引練習アプリ*"
}
function Shot($name) {
    Add-Type -AssemblyName System.Windows.Forms, System.Drawing
    $b = [System.Windows.Forms.Screen]::PrimaryScreen.Bounds
    $bmp = New-Object System.Drawing.Bitmap $b.Width, $b.Height
    [System.Drawing.Graphics]::FromImage($bmp).CopyFromScreen($b.Location, [System.Drawing.Point]::Empty, $b.Size)
    $bmp.Save((Join-Path $out $name))
}

# 利用者と同じように、何も付けずに起動する。質問なしで入り、アプリが開くはず
Start-Process "dist\KabuTrainer-Setup.exe"
$window = $null
foreach ($n in 1..180) {
    Start-Sleep 1
    $window = Get-Process KabuTrainer -ErrorAction SilentlyContinue | Where-Object MainWindowTitle
    if ($window) { break }
}
if (-not $window) { Shot "stuck.png" }
Need $window "ダブルクリックだけで入り、アプリが開く（$n 秒、画面の題は $($window.MainWindowTitle)）"
Start-Sleep 8
Shot "first-start.png"
Need (-not (Get-Process KabuTrainer-Setup -ErrorAction SilentlyContinue)) "インストーラーは終わっている"
Need (Registered) "「設定」のアプリの一覧に出る"
Need (Test-Path "$menu\アンインストール.lnk") "スタートメニューにアンインストールがある"
Need (Test-Path "$([Environment]::GetFolderPath('Desktop'))\株取引練習アプリ.lnk") "デスクトップにアイコンがある"
Need (Test-Path "$data\prices.sqlite3") "利用者のデータは別のフォルダに作る"
Get-Process KabuTrainer*, KabuTrainerWorker* -ErrorAction SilentlyContinue | Stop-Process -Force
Start-Sleep 2

$p = Start-Process "$app\KabuTrainer.exe" -ArgumentList "selfcheck", "`"$out\self`"" -PassThru -Wait
Get-Content "$out\self\result.txt" -Encoding utf8
Need ($p.ExitCode -eq 0) "練習と、裏の集計が動く"

# 株価の取得。Yahoo 側に断られることがあるので、失敗しても止めない。
# 取得した株価は、公開される確認結果 ($out) には入れない
& "$app\KabuTrainerWorker.exe" --db "$env:TEMP\net.sqlite3" update --symbols "7203.T,USDJPY=X" --hourly 2>&1 | Tee-Object "$out\update.txt"
Write-Host "株価の取得の終了コード: $LASTEXITCODE"

# 上書きで入れ直しても、データは残る
Set-Content "$data\mark.txt" "x"
Start-Process "dist\KabuTrainer-Setup.exe" -ArgumentList "/VERYSILENT" -Wait
Need ((Test-Path "$data\mark.txt") -and (Test-Path "$app\KabuTrainer.exe")) "上書きで入れ直せて、データが残る"

Start-Process "$app\unins000.exe" -ArgumentList "/VERYSILENT" -Wait
foreach ($n in 1..60) { if (-not (Test-Path $app)) { break }; Start-Sleep 1 }
Need (-not (Test-Path $app)) "アンインストールで、アプリのフォルダが消える"
Need (-not (Registered)) "アプリの一覧から消える"
Need (-not (Test-Path $menu)) "スタートメニューから消える"
Need (Test-Path "$data\mark.txt") "尋ねずに消したときは、データを残す"
$global:LASTEXITCODE = 0
