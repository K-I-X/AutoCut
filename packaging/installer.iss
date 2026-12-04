; Windows installer, built by .github/workflows/build.yml after PyInstaller fills dist\Autocut.
#define AppVersion GetEnv("APP_VERSION")
#if AppVersion == ""
  #define AppVersion "0.0.0"
#endif

[Setup]
; Fixed id so a new version installs over the old one.
AppId={{32700967-7631-4EF3-BD91-82E79910FD38}
AppName=Autocut
AppVersion={#AppVersion}
AppPublisher=K-I-X
DefaultDirName={autopf}\Autocut
DefaultGroupName=Autocut
DisableProgramGroupPage=yes
; Per-user install: no admin prompt.
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UninstallDisplayIcon={app}\Autocut.exe
OutputDir=..\dist
OutputBaseFilename=AutocutSetup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"

[Files]
Source: "..\dist\Autocut\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{group}\Autocut"; Filename: "{app}\Autocut.exe"
Name: "{autodesktop}\Autocut"; Filename: "{app}\Autocut.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\Autocut.exe"; Description: "Open Autocut"; Flags: nowait postinstall skipifsilent
