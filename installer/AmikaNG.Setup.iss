; AmikaNG modern Windows installer (Inno Setup 6+)
; Build with installer/build_inno.ps1 (requires Inno Setup: iscc.exe).
; Payload layout expected under ..\dist\inno-payload:
;   app\        AmikaNG source tree (amika_ng\, README.md, config.example.json, ...)
;   runtime\    optional bundled runtime (pydeps / native)
;   python\     optional bundled Python 3.11 embeddable/portable runtime

#define AppName "AmikaNG"
#define AppVersion "0.41.15"
#define AppPublisher "AmikaNG"
#define AppURL "https://github.com/cxzx/AmikaNG"
#define AppExe "AmikaNG.cmd"

[Setup]
AppId={{7E2B1D8A-4C6F-4B7E-9D2A-3F5C1A9B6E21}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}/issues
AppUpdatesURL={#AppURL}/releases
LicenseFile=..\LICENSE
DefaultDirName={localappdata}\Programs\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=AmikaNG-Setup-{#AppVersion}
SetupIconFile=..\amika_ng\assets\branding\AmikaNG.ico
UninstallDisplayIcon={app}\amika_ng\assets\branding\AmikaNG.ico
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
MinVersion=10.0
CloseApplications=yes

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Default.isl,compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "Start AmikaNG in background at login / 登录后后台自启"; GroupDescription: "Startup"

[Files]
Source: "..\dist\inno-payload\app\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\dist\inno-payload\runtime\*"; DestDir: "{app}\runtime"; Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "..\dist\inno-payload\python\*"; DestDir: "{app}\python"; Flags: ignoreversion recursesubdirs createallsubdirs skipifsourcedoesntexist
Source: "..\dist\inno-payload\AmikaNG.cmd"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; IconFilename: "{app}\amika_ng\assets\branding\AmikaNG.ico"
Name: "{group}\AmikaNG Deploy Doctor"; Filename: "{app}\{#AppExe}"; Parameters: "deploy doctor"; WorkingDir: "{app}"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon; IconFilename: "{app}\amika_ng\assets\branding\AmikaNG.ico"

[Run]
Filename: "{app}\{#AppExe}"; Parameters: "setup --all"; Description: "Finish environment setup / 完成环境自举"; Flags: nowait postinstall skipifsilent
Filename: "{app}\{#AppExe}"; Parameters: "deploy doctor"; Description: "Run deployment self-check / 运行部署自检"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\python\python.exe"; Parameters: "-m amika_ng service uninstall-autostart"; Flags: runhidden skipifdoesntexist; RunOnceId: "AmikaUninstallAutostart"

[UninstallDelete]
Type: files; Name: "{app}\AmikaNG.cmd"
Type: files; Name: "{app}\AmikaNG-SetupEnv.cmd"
Type: files; Name: "{app}\AmikaNG-Native.cmd"