#ifndef AppVersion
#error Define AppVersion with /DAppVersion
#endif
#ifdef Acustica
#define Product "DBVisual ACUSTICA"
#define SetupName "DBVisual-ACUSTICA"
#define ProductId "{{BA89DAB7-1498-4A23-9E81-63BD94215050}"
#else
#define Product "DBVisual"
#define SetupName "DBVisual"
#define ProductId "{{2B365F56-C829-4FE7-A607-A2A81DA18930}"
#endif
[Setup]
AppId={#ProductId}
AppName={#Product}
AppVersion={#AppVersion}
VersionInfoVersion={#NumericVersion}
VersionInfoProductVersion={#NumericVersion}
VersionInfoProductName={#Product}
VersionInfoTextVersion={#AppVersion}
VersionInfoProductTextVersion={#AppVersion}
DefaultDirName={localappdata}\Programs\{#Product}
DefaultGroupName={#Product}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist
OutputBaseFilename={#SetupName}-{#StringChange(AppVersion, "rc", "-rc.")}-Windows-x64-Setup
Compression=lzma2/fast
SolidCompression=yes
UninstallDisplayIcon={app}\{#Product}.exe

[Files]
Source: "..\dist\{#Product}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\build\MicrosoftEdgeWebView2RuntimeInstallerX64.exe"; Flags: dontcopy

#ifdef Acustica
[InstallDelete]
Type: files; Name: "{userprograms}\DBVisual ACUSTICA.lnk"
#endif

[Icons]
Name: "{group}\{#Product}"; Filename: "{app}\{#Product}.exe"

[Code]
function HasRuntime(Root: Integer): Boolean;
var
  Version: String;
begin
  Result := RegQueryStringValue(Root, 'Software\Microsoft\EdgeUpdate\Clients\{F3017226-FE2A-4295-8BDF-00C3A9A7E4C5}', 'pv', Version)
            and (Version <> '') and (Version <> '0.0.0.0');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  Result := '';
  if HasRuntime(HKLM32) or HasRuntime(HKCU) then Exit;
  ExtractTemporaryFile('MicrosoftEdgeWebView2RuntimeInstallerX64.exe');
  if not Exec(ExpandConstant('{tmp}\MicrosoftEdgeWebView2RuntimeInstallerX64.exe'), '/silent /install', '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Result := 'Could not start the Microsoft WebView2 Runtime installer.'
  else if not (HasRuntime(HKLM32) or HasRuntime(HKCU)) then
    Result := Format('Microsoft WebView2 Runtime installation failed (%d).', [Code]);
end;
