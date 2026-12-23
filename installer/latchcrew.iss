; LatchCrew per-user installer (Inno Setup 6.6 or later).
; Compile: ISCC /DPayloadDir=<verified dist\v8-onedir\LatchCrew> latchcrew.iss
; Sign (recommended for public releases): add /DSignCmd and define a matching /Ssigntool=... command.
#ifndef PayloadDir
  #error PayloadDir must identify the verified onedir payload
#endif
#define AppName "LatchCrew"
#define AppVersion "10.4.3"
#define AppExe "LatchCrew.exe"
#ifndef BootstrapExe
  #define BootstrapExe PayloadDir + "\..\..\v8-onefile\LatchCrew.exe"
#endif

[Setup]
; AppId must never change: it is how an upgrade finds the earlier install.
AppId={{B7A1E2C4-5D3F-4E8A-9C61-2F4B7D90A3E5}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppName}
VersionInfoVersion={#AppVersion}.0
VersionInfoProductName={#AppName}
VersionInfoDescription={#AppName} Setup
; Per user, so no administrator prompt. {autopf} is %LOCALAPPDATA%\Programs here.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#AppName}
DisableDirPage=auto
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
; "dynamic" follows the Windows light or dark setting.
WizardStyle=modern dynamic
SetupIconFile=..\assets\latchcrew.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
; "force" also closes the background dispatcher, which has no window, before files are replaced.
CloseApplications=force
RestartApplications=no
SetupMutex=LatchCrewSetup
SetupLogging=yes
; Setup's redirection guard is inherited by everything it starts, including LatchCrew and the agents it runs.
; They then can't follow folder links, such as the one in the Codex command-line install. Setup is not elevated.
RedirectionGuard=no
Compression=lzma2
SolidCompression=yes
OutputBaseFilename=LatchCrew-v8-Setup
OutputDir=..\dist\setup
#ifdef SignCmd
SignTool=signtool
SignedUninstaller=yes
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: desktopicon; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Extracted only into Setup's temporary folder, before any app/data installation.
Source: "{#BootstrapExe}"; DestName: "LatchCrew-preflight.exe"; Flags: dontcopy noencryption
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "..\LICENSE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\THIRD-PARTY-NOTICES.md"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; An upgrade must not keep libraries the new version no longer ships.
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--bus-dir ""{code:BusDirectory}"""
Name: "{autoprograms}\{#AppName} agent setup"; Filename: "{app}\{#AppExe}"; Parameters: "--setup --bus-dir ""{code:BusDirectory}"""
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Parameters: "--bus-dir ""{code:BusDirectory}"""; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Parameters: "--setup --bus-dir ""{code:BusDirectory}"""; Description: "Set up your agents"; Flags: postinstall nowait skipifsilent; Check: NeedsAgentSetup
Filename: "{app}\{#AppExe}"; Parameters: "--bus-dir ""{code:BusDirectory}"""; Description: "Open {#AppName}"; Flags: postinstall nowait skipifsilent; Check: not NeedsAgentSetup

[Code]
var
  BusPage: TInputDirWizardPage;
  NamePage: TInputQueryWizardPage;

function GetCurrentProcessId: LongWord;
  external 'GetCurrentProcessId@kernel32.dll stdcall';

function RunReleasePreflight(Mode: String): String;
var ResultCode: Integer; ResultFile, Arguments: String;
begin
  ResultFile := ExpandConstant('{tmp}\release-preflight.ini');
  DeleteFile(ResultFile);
  Arguments := '--installer-preflight ' + Mode + ' --current-version {#AppVersion} --result "' + ResultFile + '"';
  if not Exec(ExpandConstant('{tmp}\LatchCrew-preflight.exe'), Arguments, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    RaiseException('Could not start the GitHub release check.');
  Result := GetIniString('preflight', 'status', 'error', ResultFile);
  Log('GitHub pre-install release check: ' + Result);
end;

function StartLatestInstaller(InstallerPath, SHA256: String): Boolean;
var ResultCode, I: Integer; Arguments, ReadyFile, Status: String;
begin
  Result := False;
  ReadyFile := ExpandConstant('{tmp}\release-handoff.ini');
  DeleteFile(ReadyFile);
  Arguments := '--installer-preflight handoff --result "' + ReadyFile +
    '" --installer "' + InstallerPath + '" --sha256 ' + SHA256 +
    ' --parent-pid ' + IntToStr(GetCurrentProcessId);
  if not Exec(ExpandConstant('{tmp}\LatchCrew-preflight.exe'), Arguments, '', SW_HIDE, ewNoWait, ResultCode) then Exit;
  for I := 1 to 60 do begin
    Status := GetIniString('preflight', 'status', '', ReadyFile);
    if Status = 'error' then Exit;
    if Status = 'ready' then begin
      Result := SaveStringToFile(ChangeFileExt(InstallerPath, '.approved'), 'approved', False);
      Exit;
    end;
    Sleep(500);
  end;
end;

function InitializeSetup: Boolean;
var Status, ResultFile, Version, InstallerPath, SHA256, MessageText: String; Choice: Integer;
begin
  Result := False;
  ExtractTemporaryFile('LatchCrew-preflight.exe');
  ResultFile := ExpandConstant('{tmp}\release-preflight.ini');
  try
    Status := RunReleasePreflight('check');
    if Status = 'current' then begin
      Result := True;
      Exit;
    end;
    if Status = 'available' then begin
      Version := GetIniString('preflight', 'version', '', ResultFile);
      if WizardSilent then begin
        Log('A newer LatchCrew ' + Version + ' is available. Run the latest installer. Nothing was installed.');
        Exit;
      end;
      Choice := MsgBox('LatchCrew ' + Version + ' is available on GitHub. This installer contains {#AppVersion}.' + #13#10#13#10 +
        'Yes: download and run the latest version.' + #13#10 +
        'No: install this version instead.' + #13#10 + 'Cancel: stop without installing.', mbConfirmation, MB_YESNOCANCEL);
      if Choice = IDNO then begin
        Result := True;
        Exit;
      end;
      if Choice <> IDYES then Exit;
      Status := RunReleasePreflight('download');
      if Status = 'downloaded' then begin
        InstallerPath := GetIniString('preflight', 'installer', '', ResultFile);
        SHA256 := GetIniString('preflight', 'sha256', '', ResultFile);
        if not StartLatestInstaller(InstallerPath, SHA256) then
          MsgBox('Could not hand over to the latest installer. Nothing was installed. Run Setup again.', mbError, MB_OK);
        // The helper waits for this process to exit, then re-verifies and launches
        // the download. The two installers never run installation concurrently.
        Exit;
      end;
      if Status = 'current' then begin
        Result := True;
        Exit;
      end;
    end;
    MessageText := GetIniString('preflight', 'message', 'GitHub could not be checked.', ResultFile);
  except
    MessageText := GetExceptionMessage;
  end;
  Log('Pre-install update check failed: ' + MessageText);
  if WizardSilent then Exit;
  Result := MsgBox('Could not check or download the latest LatchCrew:' + #13#10 + MessageText + #13#10#13#10 +
    'Continue installing the included version {#AppVersion}? Choose No to stop without installing.',
    mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
end;

function BusDirectory(Param: String): String;
begin
  Result := RemoveBackslashUnlessRoot(Trim(BusPage.Values[0]));
end;

function IsDirectoryEmpty(Dir: String): Boolean;
var Entry: TFindRec;
begin
  Result := True;
  if FindFirst(AddBackslash(Dir) + '*', Entry) then begin
    try
      repeat
        if (Entry.Name <> '.') and (Entry.Name <> '..') then begin
          Result := False;
          Break;
        end;
      until not FindNext(Entry);
    finally
      FindClose(Entry);
    end;
  end;
end;

function IsLatchCrewBus(Dir: String): Boolean;
begin
  Result := FileExists(AddBackslash(Dir) + 'bus.py') and FileExists(AddBackslash(Dir) + 'receipt_store.py');
end;

function NeedsAgentSetup: Boolean;
begin
  Result := not FileExists(AddBackslash(BusDirectory('')) + 'agents.json');
end;

function IsLetter(C: Char): Boolean;
begin
  Result := ((C >= 'A') and (C <= 'Z')) or ((C >= 'a') and (C <= 'z'));
end;

function IsNameChar(C: Char): Boolean;
begin
  Result := IsLetter(C) or ((C >= '0') and (C <= '9')) or (C = '-') or (C = '_');
end;

// Same rule as party_names.py.
function IsValidName(Name: String): Boolean;
var I: Integer;
begin
  Result := (Length(Name) >= 2) and (Length(Name) <= 20);
  if Result then Result := IsLetter(Name[1]);
  if Result then
    for I := 1 to Length(Name) do
      if not IsNameChar(Name[I]) then Result := False;
  if Result then
    Result := (CompareText(Name, 'all') <> 0) and (CompareText(Name, 'none') <> 0) and (CompareText(Name, 'last') <> 0)
      and (CompareText(Name, 'dispatcher') <> 0) and (CompareText(Name, 'claude') <> 0)
      and (CompareText(Name, 'codex') <> 0) and (CompareText(Name, 'gemini') <> 0);
end;

// The Windows user name, cut down to something usable; 'Owner' if nothing is.
function SuggestedName: String;
var Full: String; I: Integer;
begin
  Full := Trim(GetUserNameString);
  Result := '';
  for I := 1 to Length(Full) do begin
    if not IsNameChar(Full[I]) then Break;
    Result := Result + Full[I];
  end;
  if not IsValidName(Result) then Result := 'Owner';
end;

procedure InitializeWizard;
begin
  BusPage := CreateInputDirPage(wpSelectDir, 'Data folder', 'Where should LatchCrew keep your messages and settings?',
    'This is separate from the program and is kept if you uninstall. Choose a new or empty folder, or an existing LatchCrew data folder.', False, '');
  BusPage.Add('Data folder:');
  BusPage.Values[0] := GetPreviousData('BusDir', ExpandConstant('{localappdata}\LatchCrew\bus'));

  NamePage := CreateInputQueryPage(BusPage.ID, 'Your name', 'What should your agents call you?',
    'Agents address you by this name, for example @' + SuggestedName + '. Use one word of 2 to 20 letters, digits, - or _.');
  NamePage.Add('Display name:', False);
  NamePage.Values[0] := GetPreviousData('OwnerName', SuggestedName);
end;

procedure RegisterPreviousData(PreviousDataKey: Integer);
begin
  SetPreviousData(PreviousDataKey, 'BusDir', BusDirectory(''));
  SetPreviousData(PreviousDataKey, 'OwnerName', Trim(NamePage.Values[0]));
end;

// An existing data folder keeps the name it has.
function ShouldSkipPage(PageID: Integer): Boolean;
begin
  Result := (PageID = NamePage.ID) and IsLatchCrewBus(BusDirectory(''));
end;

function NextButtonClick(CurPageID: Integer): Boolean;
var Dir: String;
begin
  Result := True;
  if CurPageID = BusPage.ID then begin
    Dir := BusDirectory('');
    if Dir = '' then begin
      SuppressibleMsgBox('Choose a data folder.', mbError, MB_OK, IDOK);
      Result := False;
    end else if DirExists(Dir) and not IsDirectoryEmpty(Dir) and not IsLatchCrewBus(Dir) then begin
      SuppressibleMsgBox('That folder has other files in it. Choose a new or empty folder, or an existing LatchCrew data folder.', mbError, MB_OK, IDOK);
      Result := False;
    end;
  end else if CurPageID = NamePage.ID then begin
    if not IsValidName(Trim(NamePage.Values[0])) then begin
      SuppressibleMsgBox('Use one word of 2 to 20 letters, digits, - or _, starting with a letter. Agent names such as Claude, Codex and Gemini are taken.', mbError, MB_OK, IDOK);
      Result := False;
    end;
  end;
end;

function UpdateReadyMemo(Space, NewLine, MemoUserInfoInfo, MemoDirInfo, MemoTypeInfo, MemoComponentsInfo, MemoGroupInfo, MemoTasksInfo: String): String;
begin
  Result := MemoDirInfo + NewLine + NewLine + 'Data folder:' + NewLine + Space + BusDirectory('');
  if not IsLatchCrewBus(BusDirectory('')) then
    Result := Result + NewLine + NewLine + 'Your name:' + NewLine + Space + Trim(NamePage.Values[0]);
  if MemoTasksInfo <> '' then Result := Result + NewLine + NewLine + MemoTasksInfo;
end;

function HasWebView2: Boolean;
var Version: String;
begin
  Result := (RegQueryStringValue(HKLM32, 'SOFTWARE\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version)
    or RegQueryStringValue(HKCU, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version))
    and (Version <> '') and (Version <> '0.0.0.0');
end;

// Agents post messages with "python", so say so if it is missing. The Store stub fails this test, as it should.
function HasPython: Boolean;
var ResultCode: Integer;
begin
  Result := Exec(ExpandConstant('{cmd}'), '/c python -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)"', '',
    SW_HIDE, ewWaitUntilTerminated, ResultCode) and (ResultCode = 0);
end;

procedure CurStepChanged(CurStep: TSetupStep);
var ResultCode: Integer; Arguments: String;
begin
  if CurStep <> ssPostInstall then Exit;
  Arguments := '--initialize-bus --bus-dir "' + BusDirectory('') + '"';
  if not IsLatchCrewBus(BusDirectory('')) then
    Arguments := Arguments + ' --owner-name "' + Trim(NamePage.Values[0]) + '"';
  if not Exec(ExpandConstant('{app}\{#AppExe}'), Arguments, ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    RaiseException('Could not prepare the data folder. Existing data was not changed.');
  if ResultCode <> 0 then
    RaiseException('Preparing the data folder failed. Existing data was not changed.');
  if not HasWebView2 then
    SuppressibleMsgBox('LatchCrew needs the Microsoft Edge WebView2 Runtime, which was not found. Install it from Microsoft, then open LatchCrew.', mbInformation, MB_OK, IDOK);
  if not HasPython then
    SuppressibleMsgBox('Python 3.9 or later was not found. Your agents use it to send messages: install it from python.org and tick "Add python.exe to PATH".', mbInformation, MB_OK, IDOK);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var ResultCode: Integer;
begin
  // The background dispatcher has no window to close, and holds program files open.
  if CurUninstallStep = usUninstall then
    Exec(ExpandConstant('{sys}\taskkill.exe'), '/F /IM {#AppExe}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  if (CurUninstallStep = usPostUninstall) and not UninstallSilent then
    MsgBox('LatchCrew was removed. Your messages and settings were kept in the data folder.', mbInformation, MB_OK);
end;
