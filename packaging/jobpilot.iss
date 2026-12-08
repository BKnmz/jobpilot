; Inno Setup 6 script. Build: iscc /DAppVersion=0.2.0 packaging\jobpilot.iss
; Expects the folder produced by build_windows.ps1 at <repo>\build\JobPilot (override with /DSourceDir=...).
#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\build\JobPilot"
#endif

[Setup]
AppId={{6F0B8F1E-5B0D-4C55-9E55-4A0C2B7D1A10}
AppName=JobPilot
AppVersion={#AppVersion}
AppPublisher=BKnmz
AppPublisherURL=https://github.com/BKnmz/jobpilot
DefaultDirName={localappdata}\Programs\JobPilot
DefaultGroupName=JobPilot
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\build
OutputBaseFilename=JobPilot-Setup-{#AppVersion}
SetupIconFile=jobpilot.ico
UninstallDisplayIcon={app}\jobpilot.ico
Compression=lzma2
SolidCompression=yes
DisableProgramGroupPage=yes
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\JobPilot"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.pyw"""; WorkingDir: "{app}"; IconFilename: "{app}\jobpilot.ico"
Name: "{autodesktop}\JobPilot"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.pyw"""; WorkingDir: "{app}"; IconFilename: "{app}\jobpilot.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\launcher.pyw"""; WorkingDir: "{app}"; Description: "Run JobPilot"; Flags: nowait postinstall skipifsilent

; The uninstaller removes the install folder (including pip-created files in python). 
; Documents\JobPilot (your CVs, database and API key) is never touched, except its .launcher.json lock file.
[UninstallDelete]
Type: filesandordirs; Name: "{app}\python"

; Only the lock file of a running app; everything else in Documents\JobPilot stays.
Type: files; Name: "{userdocs}\JobPilot\.launcher.json"

[Code]
// A running JobPilot (Streamlit in the app's python.exe) locks the install folder. Stop every
// python/pythonw started from the app folder, then give Windows a moment to release the files.
procedure StopJobPilot();
var
  ResultCode: Integer;
  AppPath: String;
begin
  AppPath := ExpandConstant('{app}');
  StringChangeEx(AppPath, '''', '''''', True);
  Exec('powershell.exe',
    '-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command "Get-Process python,pythonw -ErrorAction SilentlyContinue | ' +
    'Where-Object { $_.Path -and $_.Path.StartsWith(''' + AppPath + '\'', [StringComparison]::OrdinalIgnoreCase) } | Stop-Process -Force"',
    '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(1000);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  StopJobPilot();
  Result := '';
end;

function InitializeUninstall(): Boolean;
begin
  StopJobPilot();
  Result := True;
end;
