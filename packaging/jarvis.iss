; The Windows installer. Installs for the current user only, so no administrator is needed.
[Setup]
AppId={{6B0F9E0C-54C5-4B7C-9B7B-0E5A8C1F7A11}
AppName=Jarvis
AppVersion={#Version}
AppPublisher=Jarvis contributors
DefaultDirName={localappdata}\Programs\Jarvis
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.19041
OutputBaseFilename=JarvisSetup
SetupIconFile={#Source}\Jarvis.ico
UninstallDisplayIcon={app}\Jarvis.ico
LicenseFile={#Source}\LICENSE
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
AppMutex=JarvisAssistantRunning

[InstallDelete]
Type: filesandordirs; Name: "{app}\core"
Type: filesandordirs; Name: "{app}\win"
Type: filesandordirs; Name: "{app}\python"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userprograms}\Jarvis"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\win\app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\Jarvis.ico"; AppUserModelID: "app.jarvis.assistant"
Name: "{userdesktop}\Jarvis"; Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\win\app.py"""; WorkingDir: "{app}"; IconFilename: "{app}\Jarvis.ico"; AppUserModelID: "app.jarvis.assistant"; Tasks: desktop

[Tasks]
Name: desktop; Description: "Put Jarvis on the desktop"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueName: "Jarvis"; ValueType: none; Flags: uninsdeletevalue dontcreatekey

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: """{app}\win\app.py"""; Description: "Start Jarvis"; Flags: postinstall nowait skipifsilent

[UninstallDelete]
Type: filesandordirs; Name: "{app}"
Type: filesandordirs; Name: "{localappdata}\Jarvis"
