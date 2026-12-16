; Inno Setup 6 script of the per-user MTEE installer.
;
; Built by scripts/build_windows.ps1, which passes MyAppVersion (from src/mtee/__init__.py),
; SourceDir (the one-folder bundle, dist\MTEE) and OutputDir (dist). Relative paths below are
; relative to this file, so the script also compiles by hand with the defaults.
;
; The AppId ties updates and the uninstaller to earlier installs. Never change it.
; The installer installs for the current user only (no administrator rights). Uninstalling
; removes the program folder and leaves %APPDATA%\MTEE (library, playlists, settings) untouched.

#ifndef MyAppVersion
  #error MyAppVersion must be passed by scripts/build_windows.ps1 (/DMyAppVersion=...)
#endif
#ifndef SourceDir
  #define SourceDir "..\dist\MTEE"
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

#define MyAppName "MTEE"
#define MyAppExeName "MTEE.exe"

[Setup]
AppId={{4AC69CC0-4A3F-48F2-84A9-C18B92A72E35}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=MTEE
AppPublisherURL=https://github.com/foliarn/mtee
UninstallDisplayName={#MyAppName}
UninstallDisplayIcon={app}\{#MyAppExeName}
DefaultDirName={autopf}\MTEE
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=MTEE-Setup-{#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\src\mtee\resources\brand\mtee-icon.ico
LicenseFile=..\LICENSE
CloseApplications=yes
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Shortcuts:"; Flags: unchecked

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; An update never keeps files of an older version next to the new ones.
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{autoprograms}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent
