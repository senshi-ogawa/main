; Inno Setup の設定。ダブルクリックだけで最後まで入る、1つのファイルを作る。
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define AppTitle "株取引練習アプリ"

[Setup]
AppId={{6B1D2C0E-5B0B-4C58-9C1D-3E9C4F2A7D10}
AppName={#AppTitle}
AppVersion={#AppVersion}
AppVerName={#AppTitle} {#AppVersion}
AppPublisher=KabuTrainer
DefaultDirName={localappdata}\Programs\KabuTrainer
DefaultGroupName={#AppTitle}
; 管理者の権限を求めず、今の利用者だけに入れる
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
DisableWelcomePage=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
DisableFinishedPage=yes
CloseApplications=yes
RestartApplications=no
SetupIconFile=app.ico
UninstallDisplayIcon={app}\KabuTrainer.exe
UninstallDisplayName={#AppTitle}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
OutputDir=..\..\dist
OutputBaseFilename=KabuTrainer-Setup

[Languages]
Name: "japanese"; MessagesFile: "compiler:Languages\Japanese.isl"

[InstallDelete]
; 前の版の部品が混ざらないようにする。利用者のデータはこのフォルダにはない
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\..\dist\KabuTrainer\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#AppTitle}"; Filename: "{app}\KabuTrainer.exe"
Name: "{group}\アンインストール"; Filename: "{uninstallexe}"
Name: "{userdesktop}\{#AppTitle}"; Filename: "{app}\KabuTrainer.exe"

[Run]
Filename: "{app}\KabuTrainer.exe"; Flags: nowait; Check: OpenAfter

[Code]
{ Inno Setup は、尋ねることがなくても「準備完了」の画面を出す。ダブルクリックだけで進むように、
  進み具合だけを出す /SILENT で自分を起動し直す。/OPEN は、終わったらアプリを開く印 }
function HasParam(Name: String): Boolean;
var
  N: Integer;
begin
  Result := False;
  for N := 1 to ParamCount do
    if CompareText(ParamStr(N), Name) = 0 then
      Result := True;
end;

function OpenAfter: Boolean;
begin
  Result := HasParam('/OPEN');
end;

function InitializeSetup: Boolean;
var
  Code: Integer;
begin
  Result := True;
  if not WizardSilent then
    if ShellExec('', ExpandConstant('{srcexe}'), '/SILENT /OPEN', '', SW_SHOWNORMAL, ewNoWait, Code) then
      Result := False;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
begin
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
  begin
    Data := ExpandConstant('{localappdata}\KabuTrainer');
    if DirExists(Data) then
      if MsgBox('練習の記録、読み込んだ手法、株価データも消しますか？' + #13#10 + #13#10 +
                '「いいえ」を選ぶと残り、もう一度入れたときに続きから使えます。' + #13#10 +
                '「ドキュメント」に保存した練習のファイルは、どちらでも消しません。',
                mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(Data, True, True, True);
  end;
end;
