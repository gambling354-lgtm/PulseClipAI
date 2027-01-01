; Windows x64 single-file bootstrap. The actual installer uses the same
; versioned, per-user installation mechanism as binary updates.
#ifndef AppVersion
  #define AppVersion "0.36.1"
#endif
[Setup]
AppId=PulseClipAI.Bootstrap
AppName=PulseClip AI
AppVersion={#AppVersion}
AppPublisher=PulseClip AI
DefaultDirName={localappdata}\Programs\PulseClipAI
CreateAppDir=no
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
Uninstallable=no
SetupIconFile=pulseclip.ico
OutputDir=..\release-out
OutputBaseFilename=PulseClipAI_Setup_x64
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
[Languages]
Name: "russian"; MessagesFile: "compiler:Languages\Russian.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"
[Files]
Source: "..\release-stage\*"; DestDir: "{tmp}\PulseClipPayload"; Flags: recursesubdirs createallsubdirs ignoreversion deleteafterinstall
[Code]
procedure CurStepChanged(CurStep: TSetupStep);
var
  ResultCode: Integer;
  Payload, LogDir, LogFile, ResultFile, Args: String;
begin
  if CurStep = ssPostInstall then
  begin
    Payload := ExpandConstant('{tmp}\PulseClipPayload');
    LogDir := ExpandConstant('{localappdata}\PulseClipAI\install-logs');
    ForceDirectories(LogDir);
    LogFile := LogDir + '\setup-' + GetDateTimeString('yyyymmdd-hhnnss', '-', ':') + '.log';
    ResultFile := LogFile + '.json';
    WizardForm.StatusLabel.Caption := 'Проверяем зависимости и устанавливаем PulseClip AI...';
    Args := '-NoProfile -ExecutionPolicy Bypass -File "' + Payload + '\installer\setup_worker.ps1" -SourceRoot "' + Payload + '" -LogFile "' + LogFile + '" -ResultFile "' + ResultFile + '"';
    if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Args, Payload, SW_HIDE, ewWaitUntilTerminated, ResultCode) then
      RaiseException('Не удалось запустить установщик. Журнал: ' + LogFile);
    if ResultCode <> 0 then
      RaiseException('Установка не завершена. Журнал: ' + LogFile);
  end;
end;
