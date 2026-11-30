#ifndef AppVersion
#define AppVersion "1.1.0"
#endif
#ifndef SourceDir
#define SourceDir "..\dist"
#endif
#ifndef OutputDir
#define OutputDir "..\release"
#endif
[Setup]
AppId={{E04B102C-3229-45A7-B2F0-A126D97EE5A1}
AppName=Web Copy Lite
AppVersion={#AppVersion}
AppPublisher=Web Copy Lite contributors
AppPublisherURL=https://github.com/DOVEPCDIABLE/wc-light
DefaultDirName={localappdata}\Programs\Web Copy Lite
DefaultGroupName=Web Copy Lite
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir={#OutputDir}
OutputBaseFilename=web-copy-lite-{#AppVersion}-windows-x86_64-setup
Compression=lzma2
SolidCompression=yes
UninstallDisplayIcon={app}\WebCopyLite.exe
[Files]
Source: "{#SourceDir}\WebCopyLite.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceDir}\webcopy.exe"; DestDir: "{app}"; Flags: ignoreversion
[Icons]
Name: "{group}\Web Copy Lite"; Filename: "{app}\WebCopyLite.exe"
Name: "{autodesktop}\Web Copy Lite"; Filename: "{app}\WebCopyLite.exe"; Tasks: desktopicon
[Tasks]
Name: desktopicon; Description: "Create a desktop shortcut"; Flags: unchecked
[Run]
Filename: "{app}\WebCopyLite.exe"; Description: "Open Web Copy Lite"; Flags: nowait postinstall skipifsilent
