; Read by Inno Setup 6, which build.py starts. It gives Version, ProgramFolder and Icon.

#define Name "Moodle-DL"
#define WindowProgram "Moodle-DL-GUI.exe"

[Setup]
; Windows finds an older version by this, so it never changes.
AppId={{6B0D5C0E-5E2B-4B6B-9C55-0B6F2D9A7C41}
AppName={#Name}
AppVersion={#Version}
AppPublisher=C0D3D3V
AppPublisherURL=https://github.com/C0D3D3V/Moodle-DL
AppSupportURL=https://github.com/C0D3D3V/Moodle-DL/issues
VersionInfoVersion={#Version}
; Only for this user, so that nobody needs the password of an administrator.
PrivilegesRequired=lowest
DefaultDirName={autopf}\{#Name}
DisableDirPage=auto
DisableProgramGroupPage=yes
; Chromium and Qt 6 need Windows 10 1809. The browser exists only for x64, which Windows 11 on ARM emulates.
MinVersion=10.0.17763
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
ChangesEnvironment=yes
; Moodle-DL creates both while it runs, also when the task planner has started it. Setup and the
; uninstaller then ask to close it, and without message boxes they end.
AppMutex=Moodle-DL-is-running,Global\Moodle-DL-is-running
CloseApplications=yes
RestartApplications=no
Compression=lzma2/max
SolidCompression=yes
LZMANumBlockThreads=2
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\{#WindowProgram}
WizardStyle=modern

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "de"; MessagesFile: "compiler:Languages\German.isl"

[CustomMessages]
en.CommandLine=Command line:
de.CommandLine=Kommandozeile:
en.AddToPath=Make the command "moodle-dl" known to the terminal
de.AddToPath=Den Befehl "moodle-dl" im Terminal bekannt machen

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "addtopath"; Description: "{cm:AddToPath}"; GroupDescription: "{cm:CommandLine}"; Flags: unchecked

[InstallDelete]
; Files of the older version that the new one no longer has. Nothing of the user lies in this folder.
Type: filesandordirs; Name: "{app}\_internal"

[UninstallDelete]
; The same folder as in moodle_dl/part_for_videos.py. The log beside it stays.
Type: filesandordirs; Name: "{localappdata}\Moodle-DL\update-for-videos"

[Files]
Source: "{#ProgramFolder}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#Name}"; Filename: "{app}\{#WindowProgram}"; AppUserModelID: "C0D3D3V.Moodle-DL"
Name: "{autodesktop}\{#Name}"; Filename: "{app}\{#WindowProgram}"; AppUserModelID: "C0D3D3V.Moodle-DL"; Tasks: desktopicon

[Run]
Filename: "{app}\{#WindowProgram}"; Description: "{cm:LaunchProgram,{#Name}}"; Flags: nowait postinstall skipifsilent

[Code]
const
  EnvironmentKey = 'Environment';

function PathOfUser: String;
begin
  if not RegQueryStringValue(HKEY_CURRENT_USER, EnvironmentKey, 'Path', Result) then
    Result := '';
end;

function PositionInPath(Path: String): Integer;
begin
  Result := Pos(';' + Uppercase(ExpandConstant('{app}')) + ';', ';' + Uppercase(Path) + ';');
end;

procedure AddToPath;
var
  Path: String;
begin
  Path := PathOfUser;
  if PositionInPath(Path) > 0 then
    exit;
  if (Path <> '') and (Path[Length(Path)] <> ';') then
    Path := Path + ';';
  RegWriteExpandStringValue(HKEY_CURRENT_USER, EnvironmentKey, 'Path', Path + ExpandConstant('{app}'));
end;

procedure RemoveFromPath;
var
  Path: String;
  Position: Integer;
begin
  Path := PathOfUser;
  Position := PositionInPath(Path);
  if Position = 0 then
    exit;
  { The folder and the semicolon behind it, or the one before it if the folder is the last. }
  Delete(Path, Position, Length(ExpandConstant('{app}')) + 1);
  if (Position > Length(Path)) and (Path <> '') and (Path[Length(Path)] = ';') then
    Delete(Path, Length(Path), 1);
  RegWriteExpandStringValue(HKEY_CURRENT_USER, EnvironmentKey, 'Path', Path);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('addtopath') then
    AddToPath;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usPostUninstall then
    RemoveFromPath;
end;
