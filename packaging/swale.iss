; Draft Inno Setup script for Swale on Windows.
; Build the PyInstaller folder first (dist\swale), then: iscc packaging\swale.iss
#define AppName "Swale"
#define AppVersion "0.6.0"
#define AppExe "swale.exe"

[Setup]
AppId={{6C1F4C7A-2E1B-4B7E-9A55-5A11E0C0FFEE}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=Swale contributors
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
; Ask "Install for all users" (admin) or "Install for me only" (no admin).
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=..\dist
OutputBaseFilename=Swale-{#AppVersion}-Setup
SetupIconFile=..\swale\assets\swale.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional shortcuts:"

[Files]
Source: "..\dist\swale\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Launch {#AppName}"; Flags: nowait postinstall skipifsilent
