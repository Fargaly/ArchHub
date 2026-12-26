; ArchHub installer -- one double-click for a colleague.
;
; It carries the application, fetches Python 3.14.7 from python.org (pinned
; SHA-256, per-user, no PATH change) when the machine has no usable Python,
; and leaves a Start-menu and Desktop entry. It does NOT install the
; Python packages: the FIRST open of either shortcut runs ArchHub.bat, which
; runs colleague_setup.py against requirements.txt (the DESKTOP list; server
; packages are in requirements-cloud.txt and never ship) in a window the
; person can read, installing from the wheelhouse this installer carries, so
; no internet or proxy is needed, and only then opens the application. Saying the installer installed
; them sent colleagues looking for a broken install when the real work had
; simply not run yet.
; Not signed (code-signing is geo-blocked for the founder's region);
; distributed on the firm share. The setup never runs a bare-named program.

#ifndef BodyPath
#error Build with installer/build_release.ps1: BodyPath is required.
#endif
#ifndef InstalledManifestPath
#error Build with installer/build_release.ps1: InstalledManifestPath is required.
#endif
#ifndef InstalledManifestSha256
#error Build with installer/build_release.ps1: InstalledManifestSha256 is required.
#endif
#define AppName "ArchHub"
#define AppVersion "0"
; Every build has its own identity even though the beta ships under one label:
; the launcher compares BUILD_ID with the latest release to update quietly.
#ifndef BuildId
#error Build with installer/build_release.ps1: BuildId is required.
#endif
#ifndef RequirementsSha256
#error Build with installer/build_release.ps1: RequirementsSha256 is required.
#endif
#ifndef BuildMetadataPath
#error Build with installer/build_release.ps1: BuildMetadataPath is required.
#endif
#ifndef NodeRuntimePath
#error Build with installer/build_release.ps1: pinned NodeRuntimePath is required.
#endif
#ifndef NodeLicensePath
#error Build with installer/build_release.ps1: NodeLicensePath is required.
#endif
#ifndef BetterleaksPayloadPath
#error Build with installer/build_release.ps1: pinned BetterleaksPayloadPath is required.
#endif
#ifndef CompilerPayloadPath
#error Build with installer/build_release.ps1: verified CompilerPayloadPath is required.
#endif
; Every desktop wheel for CPython 3.14 win_amd64, fetched by build_release.ps1
; from requirements.txt; colleague_setup.py installs from it with --no-index.
#ifndef WheelhousePath
#error Build with installer/build_release.ps1: WheelhousePath is required.
#endif
; The authenticated Revit add-in, compiled per Revit year by
; installer/build_host_bridges.ps1 (bridges/revit|autocad/<year>/ + HOST_ARTIFACTS.json).
; Setup registers a Revit year, and the AutoCAD bundle, only when the build
; carries the broker review (build_release.ps1 -BrokerReviewPath).
#ifndef HostPayloadPath
#error Build with installer/build_release.ps1: HostPayloadPath is required.
#endif
#ifndef PreflightFilesPath
#error Build with installer/build_release.ps1: PreflightFilesPath is required.
#endif
#ifndef PreflightCodePath
#error Build with installer/build_release.ps1: PreflightCodePath is required.
#endif
#define BundledNodeSha256 GetSHA256OfFile(NodeRuntimePath)
#define PayloadExcludes "__pycache__\*,*.pyc,*.pyo,.env,.env.*,*.sqlite3,*.sqlite3-*,*.db,*.db-*,*.key,*.pem"
#define AppPublisher "Fargaly"
; Every shortcut opens ArchHub.vbs: it resolves the installed pythonw itself
; (a bare pythonw fails wherever Python was installed without Add-to-PATH)
; and hands a first run to ArchHub.bat, whose window stays open if setup
; refuses. ArchHub.bat is never a shortcut target.
#define AppExe "ArchHub.vbs"

[Setup]
; The AppId of the install already on every machine (v1.7.0), so Windows
; and Inno treat this as an UPGRADE of that entry -- one ArchHub in
; Apps & Features, same folder -- rather than a second product beside it.
AppId={{B6C0E10F-1F8E-4AAB-9A8F-4F2E3A2C4BAE}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\ArchHub
; The folder is fixed: a chooser would let one user aim the launcher at a
; folder another user can write to.
DisableDirPage=yes
DefaultGroupName=ArchHub
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=ArchHub-Setup-{#AppVersion}
Compression=lzma2/max
CompressionThreads=1
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
; ArchHub owns its explicit update handoff. Restart Manager must not close
; or restart other applications when this installer runs silently.
CloseApplications=no
RestartApplications=no
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayName={#AppName}
SetupLogging=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a Desktop shortcut"; GroupDescription: "Shortcuts:"
; Ticked by default; choosing it is the person's consent (colleague_setup.py reads
; the marker once). Unticked writes no marker, so no assistant setting is touched.
Name: "connectassistants"; Description: "Connect my AI assistants to ArchHub (adds ArchHub's end-of-turn check to Claude Code, Codex and Gemini CLI and the Workshop plugin to OpenCode; your other settings are kept)"; GroupDescription: "Assistants:"

[Files]
Source: "{#InstalledManifestPath}"; DestDir: "{app}"; DestName: "source-manifest.tsv"; Flags: ignoreversion
Source: "..\nodelang\host_addin_retarget.py"; Flags: dontcopy
; Setup preflights assistant connections before replacing application code.
#include PreflightFilesPath
Source: "{#NodeRuntimePath}"; DestDir: "{app}\runtime"; DestName: "node.exe"; Flags: ignoreversion; Check: NodeRuntimeNeedsInstall; BeforeInstall: StageLockedRuntimeBinary
Source: "{#NodeLicensePath}"; DestDir: "{app}\runtime"; DestName: "Node-LICENSE.txt"; Flags: ignoreversion
Source: "{#BetterleaksPayloadPath}\betterleaks.exe"; DestDir: "{app}\runtime\betterleaks"; DestName: "betterleaks.exe"; Flags: ignoreversion; BeforeInstall: StageLockedRuntimeBinary
Source: "{#BetterleaksPayloadPath}\manifest.json"; DestDir: "{app}\runtime\betterleaks"; Flags: ignoreversion
Source: "..\packaging\windows\licenses\Betterleaks-MIT.txt"; DestDir: "{app}\licenses"; Flags: ignoreversion
Source: "..\LICENSE.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\NOTICE"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\docs\SPEC.md"; DestDir: "{app}\docs"; Flags: ignoreversion
Source: "..\packaging\windows\licenses\Hermes-MIT.txt"; DestDir: "{app}\licenses"; Flags: ignoreversion
; Everything else of nodelang is inside archhub.body (packaging\pack_body.py, nodelang\body.py).
Source: "{#BodyPath}\archhub.body"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#BodyPath}\folder\nodelang\*"; DestDir: "{app}\nodelang"; Excludes: "{#PayloadExcludes}"; Flags: recursesubdirs ignoreversion
; The connector runtime packed by packaging\pack_runtime.py: one file read per start, not hundreds.
Source: "..\packed\*"; DestDir: "{app}\packed"; Flags: ignoreversion
Source: "{#CompilerPayloadPath}\archhub-compiler.exe"; DestDir: "{app}\runtime\acompiler"; Flags: ignoreversion; BeforeInstall: StageLockedRuntimeBinary
Source: "{#CompilerPayloadPath}\provenance.json"; DestDir: "{app}\runtime\acompiler"; Flags: ignoreversion
Source: "{#CompilerPayloadPath}\rules.json"; DestDir: "{app}\runtime\acompiler"; Flags: ignoreversion
Source: "{#CompilerPayloadPath}\NOTICE"; DestDir: "{app}\runtime\acompiler"; Flags: ignoreversion
Source: "{#CompilerPayloadPath}\LICENSES.txt"; DestDir: "{app}\runtime\acompiler"; Flags: ignoreversion
; Codex's fail-closed pre-tool hook entry (workshop_config.codex_launcher registers it).
Source: "{#HookLauncherPath}\codex_hook_launcher.exe"; DestDir: "{app}\runtime\hooks"; Flags: ignoreversion; BeforeInstall: StageLockedRuntimeBinary
; Its sha256 (executable_sha256), which repair and drift verify before registering it.
Source: "{#HookLauncherPath}\provenance.json"; DestDir: "{app}\runtime\hooks"; Flags: ignoreversion
Source: "..\tools\__init__.py"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "..\tools\ratchet.py"; DestDir: "{app}\tools"; Flags: ignoreversion
Source: "..\tools\pipeline\__init__.py"; DestDir: "{app}\tools\pipeline"; Flags: ignoreversion
Source: "..\tools\pipeline\strict_check.py"; DestDir: "{app}\tools\pipeline"; Flags: ignoreversion
Source: "..\tools\pipeline\pre_commit.py"; DestDir: "{app}\tools\pipeline"; Flags: ignoreversion
Source: "..\tools\pipeline\install_hooks.py"; DestDir: "{app}\tools\pipeline"; Flags: ignoreversion
Source: "..\tools\pipeline\record_observation.py"; DestDir: "{app}\tools\pipeline"; Flags: ignoreversion
Source: "..\tools\pipeline\build.py"; DestDir: "{app}\tools\pipeline"; Flags: ignoreversion
Source: "..\tools\pipeline\land.py"; DestDir: "{app}\tools\pipeline"; Flags: ignoreversion
; The graph owner task is re-registered from the installed copy (RefreshCleanCoordinationTask).
; Generated once for this exact build; pairs with BUILD_ID after installation.
Source: "{#BuildMetadataPath}"; DestDir: "{app}"; DestName: "BUILD_METADATA.json"; Flags: ignoreversion
; Public credential-store code only. Every user's protected data stays local.
Source: "..\app\secrets_store.py"; DestDir: "{app}\app"; Flags: ignoreversion
Source: "..\app\credential_lock.py"; DestDir: "{app}\app"; Flags: ignoreversion
Source: "..\app\__init__.py"; DestDir: "{app}\app"; Flags: ignoreversion
Source: "..\packaging\windows\licenses\ArchHub-components-MIT.txt"; DestDir: "{app}\licenses"; Flags: ignoreversion
Source: "..\bridges\rhino\archhub_mcp.py"; DestDir: "{app}\bridges\rhino"; Flags: ignoreversion
Source: "..\bridges\blender\archhub_mcp\__init__.py"; DestDir: "{app}\bridges\blender\archhub_mcp"; Flags: ignoreversion
Source: "..\bridges\sources\max_mcp\max_mcp_startup.py"; DestDir: "{app}\bridges\max"; Flags: ignoreversion
; Runtime bridge folders, whole (host_addin_retarget.RUNTIME_BRIDGES; --check-bridges refuses a missing one).
Source: "..\bridges\whatsapp\*"; DestDir: "{app}\bridges\whatsapp"; Flags: ignoreversion
Source: "..\bridges\telegram\*"; DestDir: "{app}\bridges\telegram"; Flags: ignoreversion
; Compiled add-in closure per Revit / AutoCAD year the build machine carries; none when it carries none.
Source: "{#HostPayloadPath}\bridges\revit\*"; DestDir: "{app}\bridges\revit"; Flags: recursesubdirs createallsubdirs onlyifdoesntexist skipifsourcedoesntexist; Check: CurrentBridgeBuild
Source: "{#HostPayloadPath}\bridges\autocad\*"; DestDir: "{app}\bridges\autocad"; Flags: recursesubdirs createallsubdirs onlyifdoesntexist skipifsourcedoesntexist; Check: CurrentBridgeBuild
Source: "{#HostPayloadPath}\HOST_ARTIFACTS.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\colleague_setup.py"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#WheelhousePath}\*.whl"; DestDir: "{app}\wheelhouse"; Flags: ignoreversion
Source: "ArchHub.bat"; DestDir: "{app}"; Flags: ignoreversion
; Replaces the previous launcher of the same name. User state is preserved;
; product code is reconciled against the build manifest after copying.
Source: "ArchHub.vbs"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\archhub.ico"; DestDir: "{app}"; Flags: ignoreversion

[InstallDelete]
; All retired product cleanup goes through the logged, ownership-bound pruner.

[UninstallDelete]
; Never recursively remove a directory that may contain user data.
Type: files; Name: "{app}\.setup-recovery.lock"

[Icons]
Name: "{group}\ArchHub"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\archhub.ico"; AppUserModelID: "ArchHub.ArchHub"
Name: "{group}\Uninstall ArchHub"; Filename: "{uninstallexe}"
; His click only (no agent path): re-runs this build's own Setup, SHA-256-verified, with no Python (a broken venv).
Name: "{group}\Repair ArchHub"; Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File ""{app}\nodelang\repair_install.ps1"""; IconFilename: "{app}\archhub.ico"
Name: "{autodesktop}\ArchHub"; Filename: "{app}\{#AppExe}"; IconFilename: "{app}\archhub.ico"; AppUserModelID: "ArchHub.ArchHub"; Tasks: desktopicon

[Run]
; The first open prepares the machine before any window appears; a plain
; "Open ArchHub now" left people staring at a setup window they did not expect.
Filename: "{app}\{#AppExe}"; Description: "Open ArchHub now (the first open installs what it needs, in a window you can read)"; Flags: shellexec postinstall nowait skipifsilent

[Code]


#include "host_registrations.iss"

#include "host_file_staging.iss"

var
  RuntimeRetiredFrom, RuntimeRetiredTo: TStringList;

function CurrentBridgeBuild(): Boolean;
begin
  Result := Pos('\{#BuildId}\', ExpandConstant(CurrentFileName)) > 0;
end;

procedure StageLockedRuntimeBinary();
var
  Source, Target, Extension: String;
begin
  { BeforeInstall runs once per selected payload file, including wildcard DLLs.
    A mapped image cannot be deleted, but can be renamed on the same volume.
    Its process keeps running; only the next invocation uses the new bytes. }
  Source := ExpandConstant(CurrentFileName);
  Extension := Lowercase(ExtractFileExt(Source));
  if ((Extension <> '.exe') and (Extension <> '.dll')) or
     not FileExists(Source) or not HostFileLocked(Source) then Exit;
  if RuntimeRetiredFrom = nil then
  begin
    RuntimeRetiredFrom := TStringList.Create;
    RuntimeRetiredTo := TStringList.Create;
  end;
  repeat
    Target := Source + '.old-' + IntToStr(Random(2147483647)) + '-' + IntToStr(Random(2147483647));
  until not FileExists(Target);
  if not RenameFile(Source, Target) then
    RaiseException('An active runtime binary could not be set aside: ' + Source + '. Your running agents were left untouched.');
  RuntimeRetiredFrom.Add(Source);
  RuntimeRetiredTo.Add(Target);
  Log('Runtime binary in use set aside: ' + Source + ' -> ' + Target);
end;

procedure RestoreRetiredRuntimeBinaries();
var
  I: Integer;
begin
  if RuntimeRetiredFrom = nil then Exit;
  { Inno rolls back copied files first. Restore only paths it left empty. }
  for I := RuntimeRetiredFrom.Count - 1 downto 0 do
    if not FileExists(RuntimeRetiredFrom[I]) and FileExists(RuntimeRetiredTo[I]) then
      if RenameFile(RuntimeRetiredTo[I], RuntimeRetiredFrom[I]) then
        Log('Runtime binary restored after an unfinished setup: ' + RuntimeRetiredFrom[I]);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  HookResult: Integer;
begin
  { Only this user's registrations that load from this install's bridges\revit\. }
  if CurUninstallStep = usUninstall then
  begin
    { Before [Files] go: take out exactly the end-of-turn entries this install
      wrote (matched by its installed path); every other hook stays. }
    if FileExists(ExpandConstant('{app}\.venv\Scripts\python.exe')) then
      Exec(ExpandConstant('{app}\.venv\Scripts\python.exe'),
           '-E -s -B -m nodelang.assistant_registration disconnect-hooks',
           ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, HookResult);
    RemoveOwnRevitRegistrationsIn(ExpandConstant('{userappdata}') + '\Autodesk\Revit\Addins',
                                  ExpandConstant('{app}'));
    { Before [Files] removal deletes the shipped script this compares against. }
    RemoveOwnMaxStartupScriptsIn(ExpandConstant('{localappdata}') + '\Autodesk\3dsMax',
                                 ExpandConstant('{app}') + '\bridges\max\max_mcp_startup.py');
    { Only files this install placed and still byte-identical. }
    RemoveOwnAutocadBundle(ExpandConstant('{userappdata}') + '\Autodesk\ApplicationPlugins\ArchHub.AcadMCP.bundle');
  end;
end;

function NodeRuntimeNeedsInstall(): Boolean;
var
  InstalledRuntime: String;
begin
  InstalledRuntime := ExpandConstant('{app}\runtime\node.exe');
  Result := True;
  if FileExists(InstalledRuntime) then
  begin
    { Workshop may still use this executable after the desktop closes.
      Keep identical bytes in place; an unreadable file fails installation. }
    Result := CompareText(GetSHA256OfFile(InstalledRuntime), '{#BundledNodeSha256}') <> 0;
    if not Result then
      Log('Bundled Node runtime already matches SHA-256; preserving active Workshop processes.');
  end;
end;

function VersionScore(Name: String): Integer;
var
  I, Major, Minor: Integer;
  Digits: String;
  SeenDot: Boolean;
begin
  { "Python314" -> 314, "Python39" -> 39, "pythoncore-3.14-64" -> 314,
    "Python3" -> 3: enough to rank a fresh 3.14 above an older 3.x that
    sorts after it alphabetically (Python39 > Python314 as strings). }
  Major := 0; Minor := 0; Digits := ''; SeenDot := False;
  for I := 1 to Length(Name) do
  begin
    if (Name[I] >= '0') and (Name[I] <= '9') then
      Digits := Digits + Name[I]
    else if (Name[I] = '.') and (Digits <> '') and not SeenDot then
    begin
      Major := StrToIntDef(Digits, 0); Digits := ''; SeenDot := True;
    end
    else if Digits <> '' then
      break;
  end;
  if SeenDot then
    Result := Major * 100 + StrToIntDef(Digits, 0)
  else
    Result := StrToIntDef(Digits, 0);
end;

function PythonRuns(Py: String): Boolean;
var
  Code: Integer;
begin
  Result := Exec(Py, '-c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3,14) else 1)"',
                 '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
end;

function BestPythonUnder(Base, Pattern: String): String;
var
  Rec: TFindRec;
  Best: Integer;
  Candidate: String;
begin
  { Every matching folder is a candidate; the highest version that really
    answers 3.14 wins (the wheelhouse is cp314 only). The old code kept whichever folder FindNext listed
    last, so a fresh Python314 lost to an older sibling (audit 2026-09-06). }
  Result := ''; Best := -1;
  if FindFirst(Base + '\' + Pattern, Rec) then
  begin
    try
      repeat
        if (Rec.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0) then
        begin
          Candidate := Base + '\' + Rec.Name + '\python.exe';
          if FileExists(Candidate) and (VersionScore(Rec.Name) > Best) and PythonRuns(Candidate) then
          begin
            Best := VersionScore(Rec.Name);
            Result := Candidate;
          end;
        end;
      until not FindNext(Rec);
    finally
      FindClose(Rec);
    end;
  end;
end;

function FindPython(): String;
begin
  { Absolute paths only. A bare 'py' or 'python' is resolved from the
    installer's own folder first, so a file planted beside the setup on a
    share would run before the person has consented to anything. The three
    places python.org and the Python install manager write to, per user
    first, then all users. }
  Result := BestPythonUnder(ExpandConstant('{localappdata}') + '\Python', 'pythoncore*');
  if Result <> '' then exit;
  Result := BestPythonUnder(ExpandConstant('{localappdata}') + '\Programs\Python', 'Python3*');
  if Result <> '' then exit;
  Result := BestPythonUnder(ExpandConstant('{pf}'), 'Python3*');
end;

function PythonPresent(): Boolean;
begin
  { FindPython only returns a python.exe that already answered 3.14. }
  Result := FindPython() <> '';
end;

const
  CleanCoordinationTask = 'ArchHub Clean Coordination';
  UniversalRuntimeTask = 'ArchHub Universal Runtime';

  SchedulerWaitMs = 15000;

type
  { Setup is a 32-bit process: pointers and handles are 4 bytes. }
  TBoundedStartupInfo = record
    cb: Cardinal;
    lpReserved, lpDesktop, lpTitle: Longint;
    dwX, dwY, dwXSize, dwYSize, dwXCountChars, dwYCountChars, dwFillAttribute, dwFlags: Cardinal;
    wShowWindow, cbReserved2: Word;
    lpReserved2, hStdInput, hStdOutput, hStdError: Longint;
  end;
  TBoundedProcessInfo = record
    hProcess, hThread: Longint;
    dwProcessId, dwThreadId: Cardinal;
  end;

function CreateProcessBounded(lpApplicationName, lpCommandLine: String; lpProcessAttributes, lpThreadAttributes: Longint;
  bInheritHandles: BOOL; dwCreationFlags: Cardinal; lpEnvironment: Longint; lpCurrentDirectory: String;
  var lpStartupInfo: TBoundedStartupInfo; var lpProcessInformation: TBoundedProcessInfo): BOOL;
  external 'CreateProcessW@kernel32.dll stdcall';
function WaitForProcessBounded(hHandle: Longint; dwMilliseconds: Cardinal): Cardinal;
  external 'WaitForSingleObject@kernel32.dll stdcall';
function TerminateProcessBounded(hProcess: Longint; uExitCode: Cardinal): BOOL;
  external 'TerminateProcess@kernel32.dll stdcall';
function GetExitCodeProcessBounded(hProcess: Longint; var lpExitCode: Cardinal): BOOL;
  external 'GetExitCodeProcess@kernel32.dll stdcall';
function CloseHandleBounded(hObject: Longint): BOOL;
  external 'CloseHandle@kernel32.dll stdcall';
function CreateFileBounded(lpFileName: String; dwDesiredAccess, dwShareMode: Cardinal; lpSecurityAttributes: Longint;
  dwCreationDisposition, dwFlagsAndAttributes: Cardinal; hTemplateFile: Longint): Longint;
  external 'CreateFileW@kernel32.dll stdcall';
function LockFileBounded(hFile: Longint; dwFileOffsetLow, dwFileOffsetHigh, nNumberOfBytesToLockLow, nNumberOfBytesToLockHigh: Cardinal): BOOL;
  external 'LockFile@kernel32.dll stdcall';

{ Runs Exe hidden and waits at most WaitMs. Returns its exit code, -1 when it
  was stopped at the limit, -2 when it could not start. }
function RunBounded(Exe, Params: String; WaitMs: Cardinal): Integer;
var
  Startup: TBoundedStartupInfo;
  Process: TBoundedProcessInfo;
  Code: Cardinal;
begin
  Result := -2;
  Startup.cb := 68;
  Startup.dwFlags := 1; { STARTF_USESHOWWINDOW }
  Startup.wShowWindow := SW_HIDE;
  if not CreateProcessBounded(Exe, '"' + Exe + '" ' + Params, 0, 0, False, $08000000 { CREATE_NO_WINDOW }, 0,
      ExpandConstant('{sys}'), Startup, Process) then
    exit;
  try
    if WaitForProcessBounded(Process.hProcess, WaitMs) = $102 { WAIT_TIMEOUT } then
    begin
      TerminateProcessBounded(Process.hProcess, 1);
      WaitForProcessBounded(Process.hProcess, 2000);
      Result := -1;
    end
    else if GetExitCodeProcessBounded(Process.hProcess, Code) then
      Result := Code;
  finally
    CloseHandleBounded(Process.hThread);
    CloseHandleBounded(Process.hProcess);
  end;
end;

{ The old task is removed at the next installed upgrade. It must never start
  a second application owner. No task is created or refreshed. The Task
  Scheduler can stop answering (a 50d908c upgrade hung 17 minutes in
  schtasks /End on a task that was already gone), so a missing task is left
  alone and every request is bounded. }
procedure RemoveRetiredRuntimeTask(TaskName: String);
var
  Scheduler: String;
  Code: Integer;
begin
  Scheduler := ExpandConstant('{sys}\schtasks.exe');
  Code := RunBounded(Scheduler, '/Query /TN "' + TaskName + '"', SchedulerWaitMs);
  if Code <> 0 then
  begin
    if Code = -1 then
      Log('Task Scheduler did not answer for ' + TaskName + '; left for the next upgrade.')
    else
      Log('Retired runtime task ' + TaskName + ' absent (query exit ' + IntToStr(Code) + ').');
    exit;
  end;
  RunBounded(Scheduler, '/End /TN "' + TaskName + '"', SchedulerWaitMs);
  Code := RunBounded(Scheduler, '/Delete /TN "' + TaskName + '" /F', SchedulerWaitMs);
  if Code <> 0 then
    Log('Retired runtime task ' + TaskName + ' not removed (exit ' + IntToStr(Code) + ').');
end;


{ A colleague without Python is not sent away: the setup fetches the
  python.org installer (pinned by SHA-256, over HTTPS) and runs it quietly
  for this user only, no PATH change, no py launcher; FindPython then finds
  it in the per-user Programs\Python folder. Same Python the founder runs. }
const
  PythonUrl = 'https://www.python.org/ftp/python/3.14.7/python-3.14.7-amd64.exe';
  PythonFile = 'python-3.14.7-amd64.exe';
  PythonSha256 = '9d9eb2709ef81bf5cd30db3c2096bdbc4ea10087c22e62f27d356b36f6ae9649';
  { CPython's WiX/Burn bootstrapper honors /norestart. The outer Inno
    restart controls do not propagate into this prerequisite process.
    Sources: github.com/wixtoolset/wix3/blob/develop/src/burn/engine/core.cpp
    and github.com/python/cpython/blob/3.14/Tools/msi/bundle/bootstrap/PythonBootstrapperApplication.cpp }
  PythonArgs = '/quiet /norestart InstallAllUsers=0 PrependPath=0 Include_launcher=0 Include_test=0 Shortcuts=0';

var
  PythonPage: TDownloadWizardPage;
  PythonWanted: Boolean;

function OnPythonProgress(const Url, FileName: String; const Progress, ProgressMax: Int64): Boolean;
begin
  Result := True;
end;

procedure InitializeWizard();
begin
  PythonPage := CreateDownloadPage('Python',
    'ArchHub needs Python and this machine has none: fetching 3.14.7 from python.org.',
    @OnPythonProgress);
end;

function InstallPython(): Boolean;
var
  Code: Integer;
begin
  Result := False;
  PythonPage.Clear;
  PythonPage.Add(PythonUrl, PythonFile, PythonSha256);
  if not WizardSilent() then PythonPage.Show;
  try
    try
      PythonPage.Download;
    except
      if PythonPage.AbortedByUser then
        SuppressibleMsgBox('You stopped the Python download, so ArchHub was not installed.' + #13#10 +
          'Run this setup again when you are ready, or install Python 3.14 from python.org first.',
          mbInformation, MB_OK, IDOK)
      else
        SuppressibleMsgBox('Python could not be fetched from python.org: ' + GetExceptionMessage + #13#10 +
          'Install Python 3.14 from python.org, then run this setup again.',
          mbCriticalError, MB_OK, IDOK);
      exit;
    end;
  finally
    PythonPage.Hide;
  end;
  if not Exec(ExpandConstant('{tmp}\' + PythonFile), PythonArgs, '', SW_SHOW, ewWaitUntilTerminated, Code) then
  begin
    SuppressibleMsgBox('The Python installer would not start.', mbCriticalError, MB_OK, IDOK);
    exit;
  end;
  { CPython returns Windows ERROR_SUCCESS_REBOOT_REQUIRED (3010) or
    ERROR_SUCCESS_REBOOT_INITIATED (1641), not proof of a usable runtime.
    See learn.microsoft.com/en-us/windows/win32/msi/error-codes.
    Never request an outer restart or continue installation on either result. }
  if Code = 3010 then
  begin
    Log('Python prerequisite requires a restart (3010); ArchHub installation cannot continue yet.');
    SuppressibleMsgBox('Python requires a Windows restart to finish installation. ArchHub setup will not continue yet.' + #13#10 +
      'Save your work and restart Windows when you choose, then run this setup again.',
      mbInformation, MB_OK, IDOK);
    exit;
  end;
  if Code = 1641 then
  begin
    Log('Python prerequisite reported restart initiated (1641) despite /norestart; stopping ArchHub installation.');
    SuppressibleMsgBox('The Python installer reported that a Windows restart was initiated despite restart suppression.' + #13#10 +
      'ArchHub setup will not continue. Check the system state before running setup again.',
      mbCriticalError, MB_OK, IDOK);
    exit;
  end;
  if Code <> 0 then
  begin
    SuppressibleMsgBox('The Python installer ended with code ' + IntToStr(Code) + '.', mbCriticalError, MB_OK, IDOK);
    exit;
  end;
  Result := PythonPresent();
  if not Result then
    SuppressibleMsgBox('Python was installed but could not be found afterwards. Install Python 3.14 from python.org, then run this setup again.',
      mbCriticalError, MB_OK, IDOK);
end;

procedure CloseInstallConnectors();
begin
  { Agents start the connector supervisor from ArchHub-Runtime; it swaps its connector for the new build while this
    marker exists, after the calls in flight are answered, and the agent never reconnects. Setup stops no connector
    itself: the old forced stop also matched supervisor-hosted workers and cut agents' calls. A connector holds no
    file Setup replaces (Python reads .py once; .venv is not in [Files]), and the quiet updater defers while an
    agent-hosted connector runs without its supervisor. }
  SaveStringToFile(ExpandConstant('{app}\.archhub-installing'), '{#BuildId}', False);
  Sleep(2500);
end;

{ BEGIN connector admission (the court harness compiles exactly this block) }
{ Agent connector admission for Setup (quiet_update.setup_admission), shared by ArchHub.iss and its court harness.
  Before the .archhub-installing marker or any program file: an updater-launched Setup (/ARCHHUBDRAIN=<attempt>)
  inherits only that updater's confirmed drain; a Setup run by hand drains under its own attempt; an older or
  unreadable supervisor, a malformed or foreign drain request, or a call that does not finish holds Setup with
  nothing touched. DeinitializeSetup reopens only this Setup's own attempt. }

var
  SetupDrainAttempt: String;
  AdmissionHeld: String;

procedure ReleaseSetupDrain(Runtime: String);
var
  Request: String;
  Held: AnsiString;
begin
  if SetupDrainAttempt = '' then Exit;
  Request := Runtime + '\connectors\drain-request.json';
  if LoadStringFromFile(Request, Held) and (Pos('"' + SetupDrainAttempt + '"', String(Held)) > 0) then
    DeleteFile(Request);
  SetupDrainAttempt := '';
end;

procedure OnAdmissionLog(const S: String; const Error, FirstLine: Boolean);
begin
  Log(S);
  if Pos('ARCHHUB-ADMISSION owned ', S) = 1 then
    SetupDrainAttempt := Trim(Copy(S, 25, Length(S)));
  if Pos('ArchHub connector admission held: ', S) = 1 then
    AdmissionHeld := Trim(Copy(S, 35, Length(S)));
end;

function SupervisorsIdle(Runtime: String): Boolean;
var
  Code: Integer;
  Script: String;
begin
  { True only when Windows lists no process whose command line names this runtime's mcp_supervisor.py (any
    interpreter, any slash). A path with a double quote, or a check that cannot run, is False: Setup holds. }
  Result := False;
  if Pos('"', Runtime) > 0 then Exit;
  Script := Runtime + '\mcp_supervisor.py';
  StringChangeEx(Script, '''', '''''', True);
  Result := Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
    '-NoProfile -NonInteractive -Command "$ErrorActionPreference = ''Stop''; $p = ''' + Script + '''; if (@(Get-CimInstance Win32_Process | Where-Object { ' +
    '$_.ProcessId -ne $PID -and $_.CommandLine -and $_.CommandLine.Replace(''/'', ''\'').IndexOf($p, ' +
    '[StringComparison]::OrdinalIgnoreCase) -ge 0 }).Count) { exit 3 }; exit 0"',
    '', SW_HIDE, ewWaitUntilTerminated, Code) and (Code = 0);
end;

function AdmitConnectors(AppDir, Runtime, Python, CodeDir, BuildId, Expected: String): String;
var
  AdmissionCode: Integer;
  Arguments: String;
begin
  Result := '';
  { No supervisor script, no supervisor: a fresh install, or an empty runtime folder an uninstall left behind. }
  if not FileExists(Runtime + '\mcp_supervisor.py') then
    Exit;
  if not FileExists(Python) then
  begin
    { Repair ArchHub reinstalls exactly this case. The admission check needs that Python, but with no supervisor
      process alive there is nothing to drain: Setup goes ahead. A live one, or a check that cannot run, holds. }
    if SupervisorsIdle(Runtime) then
      Exit;
    Result := 'Agent connections could not be checked because the installed Python environment is missing. Your installed files were kept.';
    Exit;
  end;
  AdmissionHeld := '';
  Arguments := '-u -E -s -B -m nodelang.quiet_update --setup-admission "' + AppDir + '" --build-id ' + BuildId;
  if Expected <> '' then
    Arguments := Arguments + ' --expect-attempt "' + Expected + '"';
  if not ExecAndLogOutput(Python, Arguments, CodeDir, SW_HIDE, ewWaitUntilTerminated, AdmissionCode, @OnAdmissionLog) then
    Result := 'Agent connections could not be checked. Your installed files were kept.'
  else if AdmissionCode <> 0 then
    Result := 'An agent is still using ArchHub (' + AdmissionHeld + '). Your installed files were kept.';
end;
{ END connector admission }

var
  SetupCompleted: Boolean;
  InstallAttempt: String;
  InstallLock: Longint;

{ BEGIN install lock (the court harness compiles exactly this block) }
procedure ReleaseInstall();
begin
  if (InstallLock <> 0) and (InstallLock <> -1) then CloseHandleBounded(InstallLock);
  InstallLock := 0;
end;

{ The byte of host_addin_retarget.LOCK that says "Setup is working". This process lives through the whole copy, none
  of our Python helpers does, and Windows frees the byte when it ends in any way. A Setup run by hand also needs the
  updater's byte. One that the updater started leaves it there, and only when the open record carries its attempt.
  Returns '' when held, else why Setup stops before it touches a file. }
function IsLink(Path: String): Boolean;
var
  Found: TFindRec;
begin
  Result := False;
  if FindFirst(Path, Found) then
  begin
    FindClose(Found);
    Result := Found.Attributes and $400 <> 0;
  end;
end;

function HoldInstall(AppDir, Attempt: String): String;
var
  Path, Folder: String;
  Bytes, Recorded: AnsiString;
  Look: Integer;
  Refused: Longint;
begin
  Result := 'ArchHub Setup could not use its own folder ' + AppDir + '. Your installed files were kept.';
  ReleaseInstall();  { a second try from the same window }
  Path := AppDir + '\.setup-recovery.lock';
  Folder := AppDir + '\.setup-recovery';
  if not ForceDirectories(AppDir) then Exit;
  if IsLink(Path) then Exit;  { the lock would be written somewhere else }
  if not FileExists(Path) then SaveStringToFile(Path, '00', False);
  { read and write; others may open it too; it must exist; no inheritance by the programs Setup starts }
  InstallLock := CreateFileBounded(Path, $C0000000, 3, 0, 3, 0, 0);
  if InstallLock = -1 then Exit;
  for Look := 1 to 20 do
  begin
    if LockFileBounded(InstallLock, 1, 0, 1, 0) then
    begin
      if LockFileBounded(InstallLock, 0, 0, 1, 0) then
      begin
        Result := '';
        Exit;
      end;
      Refused := DLLGetLastError();
      { A record behind a link is not read: it says nothing about this installation. }
      if (Attempt <> '') and not IsLink(Folder) and not IsLink(Folder + '\transaction.json') and
         LoadStringFromFile(Folder + '\transaction.json', Recorded) and
         (Pos('"attempt": "' + Attempt + '"', String(Recorded)) > 0) then
      begin
        Result := '';
        Exit;
      end;
      { Not ours: let go of the first byte again by closing, so that nobody waits for a Setup that will stop. }
      ReleaseInstall();
      InstallLock := CreateFileBounded(Path, $C0000000, 3, 0, 3, 0, 0);
      if InstallLock = -1 then Exit;
    end
    else
      Refused := DLLGetLastError();
    { 33: another process holds the byte. Any other error is not an installation. }
    if Refused <> 33 then Break;
    Sleep(500);  { an app start may be putting files back; it needs a few seconds }
  end;
  if Refused = 33 then
    Result := 'ArchHub is already being installed or updated. Your installed files were kept. Run this setup again in a few minutes.';
  ReleaseInstall();
end;

{ END install lock }

procedure DeinitializeSetup();
var RecoveryCode: Integer;
begin
  RestoreRetiredRuntimeBinaries();
  { An unfinished setup puts back every host file it set aside. }
  RestoreRetiredHostFiles();
  { Without the lock the record, the marker and the files belong to another installation. }
  if (InstallLock <> 0) and (InstallLock <> -1) then
  begin
    { The reader this Setup brought, never one that lies in the app folder: that folder may lead elsewhere. }
    if (not SetupCompleted) and FileExists(ExpandConstant('{app}\.setup-recovery\transaction.json')) then
      Exec(FindPython(), '-E -s -B "' + ExpandConstant('{tmp}\host_addin_retarget.py') + '" --restore-transaction "' + ExpandConstant('{app}') + '" "' + InstallAttempt + '"', '', SW_HIDE, ewWaitUntilTerminated, RecoveryCode);
    { Connectors come back whether setup finished or not. }
    DeleteFile(ExpandConstant('{app}\.archhub-installing'));
    ReleaseInstall();
  end;
  ReleaseSetupDrain(ExtractFileDir(ExpandConstant('{app}')) + '\ArchHub-Runtime');
end;

var
  BackupProgress: TOutputMarqueeProgressWizardPage;
  ConnectorWarnings: String;
  PostInstallFailed: Boolean;

function GetCustomSetupExitCode(): Integer;
begin
  Result := 0;
  if PostInstallFailed then Result := 10;
end;

procedure OnPostInstallLog(const S: String; const Error, FirstLine: Boolean);
begin
  Log(S);
  if not SaveStringToFile(ExpandConstant('{app}\logs\postinstall.log'), S + #13#10, True) then
    RaiseException('Post-install log could not be written.');
end;

procedure OnConnectorLog(const S: String; const Error, FirstLine: Boolean);
begin
  if PostInstallFailed then OnPostInstallLog(S, Error, FirstLine) else Log(S);
  BackupProgress.SetText(S, 'Checking existing assistant connections.');
  BackupProgress.Animate();
  if Pos('Connector warning:', S) > 0 then
    ConnectorWarnings := ConnectorWarnings + S + #13#10;
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ReadyPath: String;
  ReadyIdentity: AnsiString;
  ConnectorCode: Integer;
  PrunePython: String;
begin
  { Match the private-environment receipt schema used by colleague_setup.py.
    Preserve a same-build receipt; invalidate older setup BEFORE replacing
    application files. The launcher independently validates the environment. }
  if CurStep = ssInstall then
  begin
    CloseInstallConnectors();
    if not ForceDirectories(ExpandConstant('{app}\logs')) then
      RaiseException('Post-install log directory could not be created.');
    if not SaveStringToFile(ExpandConstant('{app}\logs\postinstall.log'), '', False) then
      RaiseException('Post-install log could not be opened.');
    ExtractTemporaryFile('host_addin_retarget.py');
    ExtractTemporaryFile('source-manifest.tsv');
    if not ExecAndLogOutput(FindPython(), '-u -E -s -B "' + ExpandConstant('{tmp}') + '\host_addin_retarget.py" --prepare "' + ExpandConstant('{app}') + '" "' + ExpandConstant('{tmp}') + '\source-manifest.tsv" {#InstalledManifestSha256} "' + InstallAttempt + '"',
        ExpandConstant('{tmp}'), SW_HIDE, ewWaitUntilTerminated, ConnectorCode, @OnPostInstallLog) then
      RaiseException('Product prune preparation could not start; installation refused.')
    else if ConnectorCode <> 0 then
      RaiseException('Product prune preparation failed; installation refused. See the install log.');
    { User data is preserved. Dropped product code is pruned after copying,
      once the complete installed inventory matches this build's manifest. }
    { Bridge DLLs for this build land in bridges\<host>\<year>\{#BuildId}\.
      A running Revit or AutoCAD keeps the DLL it already mapped. This setup
      does not replace that file, move it, or ask Restart Manager to close the host. }
    ReadyPath := ExpandConstant('{app}\.archhub-ready');
    if FileExists(ReadyPath) then
      if (not LoadStringFromFile(ReadyPath, ReadyIdentity)) or
         (Trim(String(ReadyIdentity)) <> 'venv-v1:{#BuildId}:{#RequirementsSha256}') then
        if not DeleteFile(ReadyPath) then
          RaiseException('The previous ArchHub setup marker could not be reset. Close ArchHub and retry setup.');
  end;
  { The installed build's identity, read by setup and the quiet updater. }
  if CurStep = ssPostInstall then
  begin
    PostInstallFailed := True;
    try
      HostFilesInstalled();
      { Prune reads the previous BUILD_ID time only for pre-baseline installs.
        Its own saved manifest/time survives replacement of source-manifest.tsv. }
      PrunePython := FindPython();
      OnPostInstallLog('Product prune starting: ' + PrunePython + ' --prune "' + ExpandConstant('{app}') + '" manifest={#InstalledManifestSha256}', False, True);
      if not ExecAndLogOutput(PrunePython, '-u -E -s -B "' + ExpandConstant('{app}') + '\nodelang\host_addin_retarget.py" --prune "' + ExpandConstant('{app}') + '" {#InstalledManifestSha256}',
          ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ConnectorCode, @OnPostInstallLog) then
        RaiseException('Product prune could not start (Windows error ' + IntToStr(ConnectorCode) + '); installation is incomplete.');
      OnPostInstallLog('Product prune exited ' + IntToStr(ConnectorCode), False, False);
      if ConnectorCode <> 0 then
        RaiseException('Product prune failed (exit ' + IntToStr(ConnectorCode) + '); installation is incomplete. See the install log.');
      { Retarget reviewed host payloads and retire unsupported Revit manifests.
        The helper logs third-party manifest hashes before and after its work. }
      begin
        if not ExecAndLogOutput(FindPython(), '-u -E -s -B "' + ExpandConstant('{app}') + '\nodelang\host_addin_retarget.py" "' + ExpandConstant('{app}') + '"',
            ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ConnectorCode, @OnPostInstallLog) then
          RaiseException('Host add-in retarget could not start; installation is incomplete.')
        else if ConnectorCode <> 0 then
          RaiseException('Host add-in retarget exited ' + IntToStr(ConnectorCode) + '; installation is incomplete.');
      end;
      { Retired task removal does not require the new build identity. }
      RemoveRetiredRuntimeTask(CleanCoordinationTask);
      RemoveRetiredRuntimeTask(UniversalRuntimeTask);
      { The "Connect my AI assistants" choice; the first open honours it once. }
      if WizardIsTaskSelected('connectassistants') then
      begin
        if not SaveStringToFile(ExpandConstant('{app}\.assistant-hooks-consent'), 'connect-assistants-v1', False) then
          RaiseException('The assistant connection choice could not be saved. Run setup again.');
      end
      else
        DeleteFile(ExpandConstant('{app}\.assistant-hooks-consent'));
      BackupProgress.SetText('Updating recognised assistant connections', 'Unrecognised settings are left untouched.');
      ConnectorWarnings := '';
      if not WizardSilent() then BackupProgress.Show();
      try
        if not ExecAndLogOutput(FindPython(), '-u -E -s -B -m nodelang.assistant_registration migrate-connectors',
            ExpandConstant('{app}'), SW_HIDE, ewWaitUntilTerminated, ConnectorCode, @OnConnectorLog) then
          ConnectorWarnings := 'Assistant migration could not start. Existing client settings were kept; use Settings to Repair.'
        else if ConnectorCode <> 0 then
          ConnectorWarnings := ConnectorWarnings + 'Assistant migration needs Repair in Settings; Setup completed and existing settings were kept.';
      finally
        BackupProgress.Hide();
      end;
      if ConnectorWarnings <> '' then
        Log(ConnectorWarnings);
      { Connector entries now point at ArchHub-Runtime; the supervisors start their connectors again. }
      DeleteFile(ExpandConstant('{app}\.archhub-installing'));
      { Publish success only after all required post-install work has completed. }
      if not SaveStringToFile(ExpandConstant('{app}\BUILD_ID'), '{#BuildId}', False) then
        RaiseException('The ArchHub build identity could not be saved. Run setup again.');
      { The installation is complete here, not when the user leaves the last page: ArchHub may be opened from there. }
      if not Exec(FindPython(), '-E -s -B "' + ExpandConstant('{tmp}\host_addin_retarget.py') + '" --finish-setup "' + ExpandConstant('{app}') + '" "' + InstallAttempt + '"', '', SW_HIDE, ewWaitUntilTerminated, ConnectorCode) or (ConnectorCode <> 0) then
        RaiseException('Setup recovery cleanup failed; previous version retained.');
      PostInstallFailed := False;
      SetupCompleted := True;
      ReleaseInstall();
    except
      ConnectorWarnings := 'ArchHub Setup refused: Post-install failed: ' + GetExceptionMessage();
      Log(ConnectorWarnings);
      ForceDirectories(ExpandConstant('{app}\logs'));
      SaveStringToFile(ExpandConstant('{app}\logs\postinstall.log'), ConnectorWarnings + #13#10, True);
      RaiseException(ConnectorWarnings);
    end;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  BackupCode: Integer;
  ConnectorTemp: String;
begin
  { Before any file is copied, a machine without Python 3.14 (e.g. 3.12 only)
    gets the pinned 3.14.7. If it still has none, the reason is returned: Inno
    then stops Setup showing it, with a dedicated exit code, so the quiet
    updater can tell a missing Python from any other failure. }
  Result := '';
  if PythonWanted and (not PythonPresent()) then
    if not InstallPython() then
      Result := 'ArchHub needs Python 3.14 and it could not be installed on this machine. ' +
                'Install Python 3.14 from python.org, then run this setup again.';
  if Result = '' then
  begin
    { An updater names its attempt; a Setup run by hand uses the unique name of its own temporary folder. }
    InstallAttempt := ExpandConstant('{param:ARCHHUBDRAIN|}');
    if InstallAttempt = '' then
      InstallAttempt := 'setup-{#BuildId}-' + ExtractFileName(ExpandConstant('{tmp}'));
    Result := HoldInstall(ExpandConstant('{app}'), InstallAttempt);
  end;
  if Result = '' then
  begin
    { The new classifier checks known retired shapes before deleting old code.
      A tiny extracted package has no application __init__ side effects. }
    ConnectorTemp := ExpandConstant('{tmp}\mainrel-connectors');
    ForceDirectories(ConnectorTemp + '\nodelang');
    SaveStringToFile(ConnectorTemp + '\nodelang\__init__.py', '', False);
#include PreflightCodePath
    BackupProgress := CreateOutputMarqueeProgressPage('Checking assistant connections',
      'Checking existing entries before replacing application files');
    ConnectorWarnings := '';
    if not WizardSilent() then BackupProgress.Show();
    BackupProgress.Animate();
    try
      if not ExecAndLogOutput(FindPython(), '-u -E -s -B -m nodelang.assistant_registration preflight-connectors "' + ExpandConstant('{app}') + '"', ConnectorTemp, SW_HIDE, ewWaitUntilTerminated, BackupCode, @OnConnectorLog) then
        Result := 'Assistant connector preflight could not start. Your installed files were kept.'
      else if BackupCode <> 0 then
        Result := 'Assistant connector preflight refused. Your installed files were kept.';
      if Result = '' then
        Result := AdmitConnectors(ExpandConstant('{app}'), ExtractFileDir(ExpandConstant('{app}')) + '\ArchHub-Runtime',
          ExpandConstant('{app}\.venv\Scripts\python.exe'), ConnectorTemp, '{#BuildId}', ExpandConstant('{param:ARCHHUBDRAIN|}'));
    finally
      BackupProgress.Hide();
    end;
    if ConnectorWarnings <> '' then
      Log(ConnectorWarnings);
  end;
  if Result <> '' then
    Log('ArchHub Setup refused: ' + Result);
end;

function InitializeSetup(): Boolean;
begin
  { No Python 3.14: PrepareToInstall fetches the pinned one before any file is
    copied. }
  Result := True;
  PythonWanted := not PythonPresent();
  if PythonWanted and (not WizardSilent()) then
    MsgBox('This machine has no Python 3.14.' + #13#10 +
           'Setup will fetch Python 3.14.7 from python.org (about 33 MB) and install it for you only, before it installs ArchHub.',
           mbInformation, MB_OK);
end;
