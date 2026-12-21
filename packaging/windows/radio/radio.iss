; MultiDrop-AirDrop-Setup.exe: the AirDrop radio, for the whole computer, with
; administrator rights (Inno Setup 6). MultiDrop-Setup.exe carries it and runs it
; when the computer has a Wi-Fi card it can use.
;   iscc /DAppVersion=0.4.0 packaging\windows\radio\radio.iss   (after build.ps1 filled build\radio)

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{5E0C2C7B-6C0B-4B7D-9B53-0E1C7D3D9C11}
AppName=MultiDrop AirDrop radio
AppVersion={#AppVersion}
AppPublisher=MultiDrop
AppPublisherURL=https://github.com/digitaldanis/multidrop
DefaultDirName={commonpf64}\MultiDrop Radio
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=no
PrivilegesRequired=admin
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.19041
LicenseFile=..\..\..\LICENSE
SetupIconFile=..\..\..\data\icons\multidrop.ico
UninstallDisplayIcon={app}\MultiDropRadio.exe
OutputDir=..\..\..\dist
OutputBaseFilename=MultiDrop-AirDrop-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; setup.ps1 -Stop ends the service properly; Windows' restart manager must not.
CloseApplications=no
RestartApplications=no

[Messages]
WelcomeLabel2=This lets MultiDrop send to and receive from iPhones, iPads and Macs near you with AirDrop.%n%nWindows' Wi-Fi drivers cannot talk to AirDrop. While AirDrop is on in MultiDrop, for a few minutes, a small driver of MultiDrop runs the Wi-Fi card instead: this computer has no Wi-Fi during that time. Afterwards the card gets its own driver back.%n%nSo that Windows accepts the driver, setup makes a certificate on this computer, signs the driver with it and deletes the key right away.%n%nThis is new and has been tried on few computers so far.

[Files]
Source: "setup.ps1"; Flags: dontcopy
Source: "..\..\..\build\radio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[UninstallDelete]
Type: dirifempty; Name: "{app}"

[Code]
function Script(const Path, Mode: String): Integer;
begin
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'),
              '-NoProfile -NonInteractive -ExecutionPolicy Bypass -File "' + Path + '" ' + Mode,
              '', SW_HIDE, ewWaitUntilTerminated, Result) then
    Result := -1;
end;

const
  LogHint = 'What went wrong is in %TEMP%\multidrop-radio-setup.log.';

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  Result := '';
  ExtractTemporaryFile('setup.ps1');
  if Script(ExpandConstant('{tmp}\setup.ps1'), '-Stop') <> 0 then
    Result := 'The AirDrop radio that is installed could not be stopped. ' + LogHint;
end;

var
  Failed: Boolean;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and (Script(ExpandConstant('{app}\setup.ps1'), '-Install') <> 0) then
  begin
    Failed := True;
    SuppressibleMsgBox('The AirDrop radio could not be set up. ' + LogHint, mbError, MB_OK, IDOK);
  end;
end;

function GetCustomSetupExitCode(): Integer;
begin
  if Failed then Result := 20 else Result := 0;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usUninstall) and (Script(ExpandConstant('{app}\setup.ps1'), '-Uninstall') <> 0) then
  begin
    SuppressibleMsgBox('The AirDrop radio was not removed. ' + LogHint, mbError, MB_OK, IDOK);
    Abort;
  end;
end;
