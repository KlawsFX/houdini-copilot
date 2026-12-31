; Houdini Copilot - Windows Setup (Inno Setup 6)
; Build with: python packaging/build.py   (stages the files, then runs ISCC)
; Per-user install, no admin rights. Never touches ~/.houdini_copilot.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef StageDir
  #define StageDir "..\out\release\stage"
#endif

[Setup]
; Never change this GUID: it is how a newer Setup finds the older install.
AppId={{6B0E4D3A-8C57-4F21-9A3E-1D72C5B8F094}
AppName=Houdini Copilot
AppVersion={#AppVersion}
AppVerName=Houdini Copilot {#AppVersion}
AppPublisher=KLAWS/FX
DefaultDirName={localappdata}\Programs\HoudiniCopilot
UsePreviousAppDir=yes
DisableProgramGroupPage=yes
DisableWelcomePage=no
PrivilegesRequired=lowest
; Inno Setup 6.7 switches on a Windows guard against folder links that a normal
; user made, and what Setup starts inherits it: uv (its Python sits behind such
; a link) and pip (it walks PATH) then stop with WinError 448. The guard is for
; elevated installers; this one runs with the user's own rights.
RedirectionGuard=no
ArchitecturesAllowed=x64compatible
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=no
RestartApplications=no
UninstallDisplayName=Houdini Copilot
OutputDir=..\out\release
OutputBaseFilename=HoudiniCopilot-Setup-{#AppVersion}
VersionInfoVersion=0.0.0.0
VersionInfoCompany=KLAWS/FX
VersionInfoDescription=Houdini Copilot Setup

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[InstallDelete]
; Upgrades: drop what the old version shipped so removed files do not linger.
; .venv, install.log and the user's data (~/.houdini_copilot) are not listed.
Type: filesandordirs; Name: "{app}\houdini"
Type: filesandordirs; Name: "{app}\tools"
Type: filesandordirs; Name: "{app}\docs"
Type: filesandordirs; Name: "{app}\extras"
Type: filesandordirs; Name: "{app}\usd"
Type: filesandordirs; Name: "{app}\LICENSES"

[Files]
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[UninstallDelete]
; Things the setup step created after the files were copied.
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\houdini"
Type: filesandordirs; Name: "{app}\tools"
Type: filesandordirs; Name: "{app}\docs"
Type: filesandordirs; Name: "{app}\extras"
Type: filesandordirs; Name: "{app}\usd"
Type: filesandordirs; Name: "{app}\LICENSES"
Type: files; Name: "{app}\install.py"
Type: files; Name: "{app}\install.log"
Type: files; Name: "{app}\uninstall.log"
Type: dirifempty; Name: "{app}"

[Code]
const
  HoudiniRoot = 'C:\Program Files\Side Effects Software';

var
  SetupFailed: Boolean;
  SetupFailText: String;

{ ---- finding a Python -------------------------------------------------- }

function VersionKey(const Name: String): String;
{ 'Houdini 22.0.368' -> '000022000000000368' so names compare as versions. }
var
  S, Part: String;
  P: Integer;
begin
  Result := '';
  S := Name;
  P := Pos(' ', S);
  if P > 0 then
    S := Copy(S, P + 1, Length(S));
  while S <> '' do
  begin
    P := Pos('.', S);
    if P > 0 then
    begin
      Part := Copy(S, 1, P - 1);
      S := Copy(S, P + 1, Length(S));
    end
    else
    begin
      Part := S;
      S := '';
    end;
    while Length(Part) < 6 do
      Part := '0' + Part;
    Result := Result + Part;
  end;
end;

function BestPythonIn(const HoudiniDir: String): String;
{ The highest python3* folder that really holds a python.exe. }
var
  FindRec: TFindRec;
  Best, Exe: String;
begin
  Result := '';
  Best := '';
  if FindFirst(HoudiniDir + '\python3*', FindRec) then
  try
    repeat
      if (FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
      begin
        Exe := HoudiniDir + '\' + FindRec.Name + '\python.exe';
        if FileExists(Exe) and (CompareStr(FindRec.Name, Best) > 0) then
        begin
          Best := FindRec.Name;
          Result := Exe;
        end;
      end;
    until not FindNext(FindRec);
  finally
    FindClose(FindRec);
  end;
end;

function FindHoudiniPython: String;
{ Python of the newest Houdini install, or '' when there is none. }
var
  FindRec: TFindRec;
  BestKey, Key, Exe: String;
begin
  Result := '';
  BestKey := '';
  if FindFirst(HoudiniRoot + '\Houdini *', FindRec) then
  try
    repeat
      if (FindRec.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0 then
      begin
        Key := VersionKey(FindRec.Name);
        Exe := BestPythonIn(HoudiniRoot + '\' + FindRec.Name);
        if (Exe <> '') and (CompareStr(Key, BestKey) > 0) then
        begin
          BestKey := Key;
          Result := Exe;
        end;
      end;
    until not FindNext(FindRec);
  finally
    FindClose(FindRec);
  end;
end;

function HoudiniInstalled: Boolean;
var
  FindRec: TFindRec;
begin
  Result := False;
  if FindFirst(HoudiniRoot + '\Houdini *', FindRec) then
  begin
    Result := True;
    FindClose(FindRec);
  end;
end;

function CommandWorks(const Cmd: String): Boolean;
{ True when "<Cmd> -c <check python is 3.10+>" exits 0 (hidden window). }
var
  Code: Integer;
begin
  Result := Exec(ExpandConstant('{cmd}'),
    '/S /C "' + Cmd + ' -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>nul"',
    '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
end;

function FindPythonCommand: String;
{ Command prefix (already quoted) that runs a usable Python, or ''. }
var
  Houdini: String;
begin
  Houdini := FindHoudiniPython;
  if Houdini <> '' then
  begin
    Result := '"' + Houdini + '"';
    Exit;
  end;
  if CommandWorks('py -3') then
    Result := 'py -3'
  else if CommandWorks('python') then
    Result := 'python'
  else
    Result := '';
end;

function RunInstallPy(const PythonCmd, Flags, LogFile: String): Integer;
{ Runs install.py hidden, output captured to LogFile. Returns the exit code,
  or -1 when it could not be started. }
var
  Code: Integer;
  Params: String;
begin
  Params := '/S /C "set "PYTHONUTF8=1"& ' + PythonCmd + ' "' +
    ExpandConstant('{app}\install.py') + '" ' + Flags + ' > "' + LogFile + '" 2>&1"';
  if Exec(ExpandConstant('{cmd}'), Params, ExpandConstant('{app}'), SW_HIDE,
          ewWaitUntilTerminated, Code) then
    Result := Code
  else
    Result := -1;
end;

{ ---- wizard ------------------------------------------------------------ }

function NextButtonClick(CurPageID: Integer): Boolean;
begin
  Result := True;
  if (CurPageID = wpWelcome) and not WizardSilent then
  begin
    if not HoudiniInstalled then
    begin
      if FindPythonCommand = '' then
        Result := MsgBox(
          'No Houdini was found in ' + HoudiniRoot + ', and no Python 3.10 or newer was found either.' + #13#10#13#10 +
          'Houdini Copilot is a panel for SideFX Houdini 20.5 or newer, and its setup needs a Python. ' +
          'You can continue and copy the files, but the setup step will fail until Houdini (or Python) is installed. ' +
          'Run this Setup again afterwards.' + #13#10#13#10 + 'Continue anyway?',
          mbError, MB_YESNO or MB_DEFBUTTON2) = IDYES
      else
        Result := MsgBox(
          'No Houdini was found in ' + HoudiniRoot + '.' + #13#10#13#10 +
          'Houdini Copilot is a panel for SideFX Houdini 20.5 or newer. If your Houdini is installed ' +
          'somewhere else, continue; otherwise install Houdini first and run this Setup again.' + #13#10#13#10 +
          'Continue?',
          mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
    end;
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  PythonCmd, LogFile: String;
  Code: Integer;
begin
  if CurStep <> ssPostInstall then
    Exit;
  LogFile := ExpandConstant('{app}\install.log');
  PythonCmd := FindPythonCommand;
  if PythonCmd = '' then
  begin
    SaveStringToFile(LogFile,
      'ERROR: no Python found. Install Houdini 20.5+ (it ships a Python) or Python 3.10+, ' +
      'then run this Setup again.' + #13#10, False);
    SetupFailed := True;
    SetupFailText := 'The files were copied, but no Python was found to finish the setup. ' +
      'Install Houdini 20.5 or newer (or Python 3.10+) and run this Setup again.' + #13#10#13#10 +
      'Details: ' + LogFile;
    Exit;
  end;
  Code := RunInstallPy(PythonCmd, '', LogFile);
  if Code <> 0 then
  begin
    SetupFailed := True;
    SetupFailText := 'The files were copied, but the setup step failed (code ' + IntToStr(Code) + '), ' +
      'so the Copilot panel is not ready yet. Open this log to see why:' + #13#10#13#10 + LogFile + #13#10#13#10 +
      'Fix the problem it names (for example start Houdini once, or check the internet connection) ' +
      'and run this Setup again.';
  end;
end;

function GetCustomSetupExitCode: Integer;
{ A silent run (the panel's Update button) has no Finished page to show a
  failed setup step, so it is reported as exit code 10 instead of 0. }
begin
  if SetupFailed then
    Result := 10
  else
    Result := 0;
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpFinished then
  begin
    if SetupFailed then
      WizardForm.FinishedLabel.Caption := SetupFailText
    else
      WizardForm.FinishedLabel.Caption :=
        'Houdini Copilot is installed. Restart Houdini, then open the panel from any pane''s tab menu (Copilot) ' +
        'or the Copilot shelf. Pick your AI under Settings (top right of the panel).' + #13#10#13#10 +
        'Your chats, notes and settings live in your user folder (.houdini_copilot) and are never touched by Setup or uninstall.';
  end;
end;

{ ---- uninstall --------------------------------------------------------- }

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  PythonCmd, VenvPy: String;
  Code: Integer;
begin
  if CurUninstallStep <> usUninstall then
    Exit;
  { Remove the Houdini package file install.py wrote. Prefer the venv python
    (it is ours and still there); fall back to the same search as install. }
  VenvPy := ExpandConstant('{app}\.venv\Scripts\python.exe');
  if FileExists(VenvPy) then
    PythonCmd := '"' + VenvPy + '"'
  else
    PythonCmd := FindPythonCommand;
  if (PythonCmd <> '') and FileExists(ExpandConstant('{app}\install.py')) then
    Code := RunInstallPy(PythonCmd, '--uninstall', ExpandConstant('{app}\uninstall.log'));
  { The folders are removed by [UninstallDelete]. ~/.houdini_copilot is never touched. }
end;
