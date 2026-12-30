Add-Type -AssemblyName System.Windows.Forms
$ErrorActionPreference='Stop'
$root=Join-Path $env:LOCALAPPDATA 'Programs\PulseClipAI'
$versions=Join-Path $root 'versions'
try {
  $current=(Get-Content -LiteralPath (Join-Path $root 'current.txt') -Raw).Trim()
  $currentDir=Split-Path -Parent $current
  $installed=@(Get-ChildItem -LiteralPath $versions -Directory | Where-Object {
      $_.FullName -ne $currentDir -and
      (Test-Path -LiteralPath (Join-Path $_.FullName 'PulseClipAI.exe')) -and
      (Test-Path -LiteralPath (Join-Path $_.FullName 'PulseClipWorker.exe'))
  } | Sort-Object CreationTime -Descending)
  if($installed.Count -eq 0){throw 'No previous installed version found.'}
  $previous=$installed[0]
  $exe=Join-Path $previous.FullName 'PulseClipAI.exe'
  $worker=Join-Path $previous.FullName 'PulseClipWorker.exe'
  $answer=[Windows.Forms.MessageBox]::Show("Restore $($previous.Name)? Your settings, history and videos will remain. Close all PulseClip AI windows first.",'PulseClip AI','YesNo','Question')
  if($answer -ne 'Yes'){exit 0}
  if(Get-Process PulseClipAI,PulseClipWorker -ErrorAction SilentlyContinue){throw 'Close all PulseClip AI processes and retry.'}
  & $worker --packaged-self-test
  if($LASTEXITCODE -ne 0){throw 'Previous version failed self-test; current shortcuts unchanged.'}
  $shell=New-Object -ComObject WScript.Shell
  foreach($d in @([Environment]::GetFolderPath('DesktopDirectory'),(Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs'))){
    if($d){$link=$shell.CreateShortcut((Join-Path $d 'PulseClip AI.lnk'));$link.TargetPath=$exe;$link.WorkingDirectory=$previous.FullName;$link.IconLocation=$exe+',0';$link.Save()}
  }
  $tmp=Join-Path $root 'current.tmp'
  $exe | Set-Content -LiteralPath $tmp -Encoding UTF8
  Move-Item -LiteralPath $tmp -Destination (Join-Path $root 'current.txt') -Force
  $key='HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PulseClipAI'
  if(Test-Path $key){Set-ItemProperty -Path $key -Name DisplayVersion -Value ($previous.Name.Split('-')[0]);Set-ItemProperty -Path $key -Name DisplayIcon -Value $exe}
  [Windows.Forms.MessageBox]::Show('Previous version restored. Launch PulseClip AI from its shortcut.')
}catch{[Windows.Forms.MessageBox]::Show($_.Exception.Message);exit 1}
