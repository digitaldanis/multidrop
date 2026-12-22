; MultiDrop-Setup.exe: per-user install, no admin rights (Inno Setup 6).
;   iscc /DAppVersion=0.4.0 packaging\windows\multidrop.iss   (after building dist\MultiDrop.exe
;   and build\mirror, the screen mirroring engine: packaging\windows\make_mirror_pack.py)
; The "Send to" shortcut and the Run value have the same names as in
; src/multidrop/winshell.py, so the tray menu and the installer switch the same entries.
; The firewall rule is per machine: the "firewall" task asks Windows once for admin
; rights (MultiDrop.exe --allow-network); everything else stays per user.
; AirDrop's radio (packaging\windows\radio) is a setup program of its own, because it
; is a Windows service: it comes along as {app}\radio and is run here, or later from
; MultiDrop's window, on computers with a Wi-Fi card it can drive.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#define RunKey "Software\Microsoft\Windows\CurrentVersion\Run"
#define FirewallRule "MultiDrop (local network)"
#define LinkLocalRule "MultiDrop (link-local)"
#define RadioSetup "MultiDrop-AirDrop-Setup.exe"
; AppId of radio.iss
#define RadioKey "Software\Microsoft\Windows\CurrentVersion\Uninstall\{5E0C2C7B-6C0B-4B7D-9B53-0E1C7D3D9C11}_is1"

[Setup]
AppId={{10B10BCF-89B1-4852-A0E7-0464EA70C45A}
AppName=MultiDrop
AppVersion={#AppVersion}
AppPublisher=MultiDrop
AppPublisherURL=https://github.com/digitaldanis/multidrop
DefaultDirName={localappdata}\Programs\MultiDrop
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
LicenseFile=..\..\LICENSE
SetupIconFile=..\..\data\icons\multidrop.ico
UninstallDisplayIcon={app}\MultiDrop.exe
OutputDir=..\..\dist
OutputBaseFilename=MultiDrop-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; The tray app has no window: close it for updates and uninstalling.
CloseApplications=force
RestartApplications=no

[Tasks]
Name: sendto; Description: "Show MultiDrop in Explorer's ""Send to"" menu"
Name: autostart; Description: "Start MultiDrop with Windows"
Name: firewall; Description: "Let phones on my Wi-Fi reach MultiDrop (Windows asks for permission once)"
Name: airdrop; Description: "Set up AirDrop for this PC's Wi-Fi card (new; Windows asks for permission once)"; Check: HasRadioCard
Name: desktopicon; Description: "Desktop shortcut"; Flags: unchecked

[Files]
Source: "..\..\dist\MultiDrop.exe"; DestDir: "{app}"; Flags: ignoreversion
; AirPlay screen mirroring: doubletake and its private GStreamer (win_mirror.py).
Source: "..\..\build\mirror\*"; DestDir: "{app}\mirror"; Flags: ignoreversion recursesubdirs
Source: "..\..\dist\{#RadioSetup}"; DestDir: "{app}\radio"; Flags: ignoreversion

[Icons]
Name: "{userprograms}\MultiDrop"; Filename: "{app}\MultiDrop.exe"
Name: "{usersendto}\MultiDrop"; Filename: "{app}\MultiDrop.exe"; Tasks: sendto
Name: "{userdesktop}\MultiDrop"; Filename: "{app}\MultiDrop.exe"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "{#RunKey}"; ValueType: string; ValueName: "MultiDrop"; \
  ValueData: """{app}\MultiDrop.exe"" --no-browser"; Flags: uninsdeletevalue; Tasks: autostart

[Run]
Filename: "{app}\MultiDrop.exe"; Description: "Start MultiDrop"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; Also switched on later from the tray menu.
Type: files; Name: "{usersendto}\MultiDrop.lnk"

[Code]
{ A MediaTek card, as in src/multidrop_radio/cards.py. }
function HasRadioCard(): Boolean;
var
  Names: TArrayOfString;
  I: Integer;
begin
  Result := False;
  if RegGetSubkeyNames(HKLM, 'SYSTEM\CurrentControlSet\Enum\PCI', Names) then
    for I := 0 to GetArrayLength(Names) - 1 do
      if (Pos('VEN_14C3&DEV_', Uppercase(Names[I])) = 1) and
         (Pos('|' + Copy(Uppercase(Names[I]), 14, 4) + '|', '|7961|0608|7922|0616|7920|7925|') > 0) then
        Result := True;
end;

function RadioVersion(): String;
begin
  if not RegQueryStringValue(HKLM64, '{#RadioKey}', 'DisplayVersion', Result) then
    Result := '';
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
begin
  { Also brings a radio that was set up from MultiDrop's window up to date. }
  if (CurStep = ssPostInstall) and (RadioVersion() <> '{#AppVersion}') and
     (WizardIsTaskSelected('airdrop') or (RadioVersion() <> '')) then
    ShellExec('runas', ExpandConstant('{app}\radio\{#RadioSetup}'),
              '/SILENT /SUPPRESSMSGBOXES /NORESTART', '', SW_SHOW, ewWaitUntilTerminated, ResultCode);
  { ShellExec instead of [Run]: saying "No" to the admin prompt is no error,
    MultiDrop then offers it again in its window. }
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('firewall') then
    ShellExec('runas', ExpandConstant('{app}\MultiDrop.exe'), '--allow-network', '',
              SW_HIDE, ewWaitUntilTerminated, ResultCode);
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  ResultCode: Integer;
  Radio: String;
begin
  if (CurUninstallStep = usUninstall) and
     RegQueryStringValue(HKLM64, '{#RadioKey}', 'UninstallString', Radio) then
    ShellExec('runas', RemoveQuotes(Radio), '/SILENT /SUPPRESSMSGBOXES /NORESTART', '',
              SW_SHOW, ewWaitUntilTerminated, ResultCode);
  if CurUninstallStep = usUninstall then
    { Added by the installer or by MultiDrop itself; needs admin rights to go. }
    { One admin prompt for both rules (winshell.py: FIREWALL_RULE, LINK_LOCAL_RULE). }
    ShellExec('runas', ExpandConstant('{sys}\cmd.exe'),
              '/c netsh advfirewall firewall delete rule name="{#FirewallRule}" & ' +
              'netsh advfirewall firewall delete rule name="{#LinkLocalRule}"', '',
              SW_HIDE, ewWaitUntilTerminated, ResultCode);
  { The tray menu may have added it without the installer task. }
  if CurUninstallStep = usPostUninstall then
    RegDeleteValue(HKEY_CURRENT_USER, '{#RunKey}', 'MultiDrop');
end;
