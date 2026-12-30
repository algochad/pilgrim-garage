; Inno Setup script for Pilgrim Garage (optional; no admin rights needed if installed per-user).
#define MyAppName "Pilgrim Garage"
#define MyAppVersion "0.1.0"
#define MyAppPublisher "Pilgrim Garage contributors"
[Setup]
AppId={{7C0C1B4E-5B0E-4B6E-9B6E-2C1F0A4D2E11}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={localappdata}\Programs\PilgrimGarage
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
OutputBaseFilename=PilgrimGarage-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\assets\icon.ico
[Files]
Source: "..\dist\PilgrimGarage\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\PilgrimGarage.exe"
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\PilgrimGarage.exe"; Tasks: desktopicon
[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
[Run]
Filename: "{app}\PilgrimGarage.exe"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
