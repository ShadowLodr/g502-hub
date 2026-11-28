; Inno Setup script for the Windows installer. build.ps1 passes AppVersion, Commit and
; SourceDir (PyInstaller's dist\G502Hub folder) on the ISCC command line.
; Installs per user (no admin prompt), like the Linux install script.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef Commit
  #define Commit "dev"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\G502Hub"
#endif

[Setup]
AppId={{6B0E6F1C-5A0B-4C59-9C4B-502A0B502A0B}
AppName=G502 Hub
AppVersion={#AppVersion}+{#Commit}
AppVerName=G502 Hub {#AppVersion} ({#Commit})
AppPublisher=G502 Hub contributors
AppPublisherURL=https://github.com/ShadowLodr/g502-hub
AppSupportURL=https://github.com/ShadowLodr/g502-hub/issues
DefaultDirName={localappdata}\Programs\G502 Hub
DefaultGroupName=G502 Hub
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=G502Hub-{#Commit}-setup
OutputDir=..\..\dist
SetupIconFile=G502Hub.ico
UninstallDisplayIcon={app}\G502Hub.exe
UninstallDisplayName=G502 Hub
LicenseFile=..\..\LICENSE
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
; Updates run this installer while the old copy may still be shutting down
CloseApplications=force
RestartApplications=no

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked
Name: "autostart"; Description: "Start G502 Hub in the tray when I sign in (keeps live lighting and rules running)"; GroupDescription: "Startup:"; Flags: unchecked

[InstallDelete]
; A fresh copy of the frozen app every time, so no stale module lingers between versions
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\G502 Hub"; Filename: "{app}\G502Hub.exe"; AppUserModelID: "G502Hub.G502Hub"
Name: "{autodesktop}\G502 Hub"; Filename: "{app}\G502Hub.exe"; Tasks: desktopicon; AppUserModelID: "G502Hub.G502Hub"

[Registry]
; The same value Settings > Start at login writes, so the two stay in step
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "G502 Hub"; ValueData: """{app}\G502Hub.exe"" --tray"; Tasks: autostart; Flags: uninsdeletevalue

[Run]
; Not skipped when silent: that's how a self-update starts the new copy
Filename: "{app}\G502Hub.exe"; Description: "{cm:LaunchProgram,G502 Hub}"; Flags: nowait postinstall

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/f /im G502Hub.exe"; Flags: runhidden; RunOnceId: "StopApp"

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  // Settings > Start at login may have added it even if the task wasn't picked
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, 'Software\Microsoft\Windows\CurrentVersion\Run', 'G502 Hub');
end;
