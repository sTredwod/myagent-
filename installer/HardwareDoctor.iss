#ifndef AppVersion
  #define AppVersion "1.3.0"
#endif

#ifndef SourceDir
  #error "SourceDir must be passed from build_installer.ps1"
#endif

#ifndef OutputDir
  #define OutputDir "release"
#endif

#define AppName "Hardware Doctor"
#define AppPublisher "Hardware Doctor"

[Setup]
AppId={{A9E5D2F1-7C14-4B98-A62A-1D72E3F8C510}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\Hardware Doctor
DefaultGroupName=Hardware Doctor
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=HardwareDoctor_Setup_{#AppVersion}
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
Uninstallable=yes
UninstallDisplayName=Hardware Doctor
UninstallDisplayIcon={app}\HardwareDoctor.exe
SetupLogging=yes
CloseApplications=yes
RestartApplications=no
UsePreviousAppDir=yes
DisableWelcomePage=no
VersionInfoVersion={#AppVersion}.0
VersionInfoCompany={#AppPublisher}
VersionInfoDescription=Hardware Doctor Windows installer
VersionInfoProductName=Hardware Doctor

[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"

[Tasks]
Name: "desktopicon"; Description: "Создать ярлык на рабочем столе"; GroupDescription: "Дополнительные ярлыки:"; Flags: checkedonce

[Dirs]
Name: "{localappdata}\HardwareDoctor"; Flags: uninsneveruninstall
Name: "{localappdata}\HardwareDoctor\data"; Flags: uninsneveruninstall
Name: "{localappdata}\HardwareDoctor\reports"; Flags: uninsneveruninstall
Name: "{localappdata}\HardwareDoctor\logs"; Flags: uninsneveruninstall

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Hardware Doctor"; Filename: "{app}\HardwareDoctor.exe"; WorkingDir: "{app}"
Name: "{autodesktop}\Hardware Doctor"; Filename: "{app}\HardwareDoctor.exe"; WorkingDir: "{app}"; Tasks: desktopicon

[Run]
Filename: "{app}\HardwareDoctor.exe"; Description: "Запустить Hardware Doctor"; Flags: nowait postinstall skipifsilent
