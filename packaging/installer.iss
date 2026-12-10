; Inno Setup script - builds TelegramBroadcast-Setup-1.1.0.exe
; Requires Inno Setup 6 (https://jrsoftware.org/isinfo.php). Run after PyInstaller:
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" packaging\installer.iss
#define AppName "OwnerIT Telegram Broadcast"
#define AppVersion "1.1.0"
#define AppExe "TelegramBroadcast.exe"

[Setup]
AppId={{6B1E8C2A-6F0B-4C8E-9B8B-0A7E2B7F4D11}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher=OwnerIT
AppPublisherURL=https://itfortheowner.com
DefaultDirName={localappdata}\Programs\OwnerIT Telegram Broadcast
DefaultGroupName={#AppName}
PrivilegesRequired=lowest
OutputDir=..\installer-output
OutputBaseFilename=TelegramBroadcast-Setup-{#AppVersion}
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\{#AppExe}
Compression=lzma2
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
WizardStyle=modern

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
Source: "..\dist\TelegramBroadcast\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"
Name: "{group}\{#AppName} - Demo (practice, sends nothing)"; Filename: "{app}\{#AppExe}"; Parameters: "--demo"
Name: "{group}\User Guide"; Filename: "{app}\_internal\docs\USER_GUIDE.md"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "Start {#AppName} now"; Flags: nowait postinstall skipifsilent

; Note: uninstalling does NOT delete %APPDATA%\OwnerIT Telegram Broadcast (your contacts, consent
; records and history) or the login stored in Windows Credential Manager. Use Settings > Log out first.
