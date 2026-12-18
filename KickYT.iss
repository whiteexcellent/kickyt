[Setup]
AppId=whiteexcellent.KickYT
AppName=KickYT
AppVersion={#ReleaseVersion}
DefaultDirName={localappdata}\Programs\KickYT
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
OutputDir=dist
OutputBaseFilename=KickYT-Setup-x64
UninstallDisplayIcon={app}\KickYT.exe
Compression=lzma2/fast
SolidCompression=yes
CloseApplications=no
WizardStyle=modern

[Files]
Source: "dist\KickYT\KickYT.exe"; DestDir: "{app}"; Flags: ignoreversion
Source: "dist\KickYT\_internal\*"; DestDir: "{app}\_internal"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\KickYT"; Filename: "{app}\KickYT.exe"; WorkingDir: "{app}"

[Run]
Filename: "{app}\KickYT.exe"; Description: "KickYT"; Flags: nowait postinstall skipifsilent
