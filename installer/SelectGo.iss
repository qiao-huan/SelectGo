; 选即 SelectGo 安装版（Inno Setup 6）
; 由 scripts/build.py 通过 /DMyAppVersion=... /DMyAppSourceDir=... /DMyOutputDir=... 传入参数

#ifndef MyAppVersion
  #define MyAppVersion "0.0.0"
#endif
#ifndef MyAppSourceDir
  #define MyAppSourceDir "..\dist\SelectGo"
#endif
#ifndef MyOutputDir
  #define MyOutputDir "..\dist"
#endif

[Setup]
AppId={{8F3B2E54-7A1C-4D2B-9B64-5C1E6D7A9F20}
AppName=选即 SelectGo
AppVersion={#MyAppVersion}
AppVerName=选即 SelectGo {#MyAppVersion}
AppPublisher=SelectGo
AppPublisherURL=https://github.com/qiao-huan/SelectGo
AppSupportURL=https://github.com/qiao-huan/SelectGo
AppUpdatesURL=https://github.com/qiao-huan/SelectGo/releases
DefaultDirName={localappdata}\Programs\SelectGo
DefaultGroupName=选即 SelectGo
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir={#MyOutputDir}
OutputBaseFilename=SelectGo-Setup-{#MyAppVersion}
SetupIconFile=..\assets\icon.ico
UninstallDisplayIcon={app}\SelectGo.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
SetupLogging=yes
VersionInfoVersion={#MyAppVersion}

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："; Flags: unchecked

[Files]
Source: "{#MyAppSourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\选即 SelectGo"; Filename: "{app}\SelectGo.exe"
Name: "{autoprograms}\卸载 选即 SelectGo"; Filename: "{uninstallexe}"
Name: "{autodesktop}\选即 SelectGo"; Filename: "{app}\SelectGo.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\SelectGo.exe"; Parameters: "--silent"; Description: "启动 选即 SelectGo"; Flags: nowait postinstall skipifsilent
