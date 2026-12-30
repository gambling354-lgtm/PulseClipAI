# Preserve all recording files, analysis history, models and preferences.
Add-Type -AssemblyName System.Windows.Forms
$ErrorActionPreference='Stop'
$Root=Join-Path $env:LOCALAPPDATA 'Programs\PulseClipAI'
$answer=[Windows.Forms.MessageBox]::Show('Remove PulseClip AI program files? Video files, saved clips, settings and models will remain.','PulseClip AI','YesNo','Question')
if($answer -ne 'Yes'){exit 0}
if(Get-Process PulseClipAI,PulseClipWorker -ErrorAction SilentlyContinue){[Windows.Forms.MessageBox]::Show('Close PulseClip AI and its workers before uninstalling.');exit 1}
try {
  foreach($d in @([Environment]::GetFolderPath('DesktopDirectory'),(Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs'))){
    if($d){$link=Join-Path $d 'PulseClip AI.lnk';if(Test-Path -LiteralPath $link){Remove-Item -LiteralPath $link -Force}}
  }
  if(Test-Path -LiteralPath $Root){Remove-Item -LiteralPath $Root -Recurse -Force}
  Remove-Item -LiteralPath 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PulseClipAI' -Force -ErrorAction SilentlyContinue
  [Windows.Forms.MessageBox]::Show('PulseClip AI removed. Your data remains.')
}catch{[Windows.Forms.MessageBox]::Show($_.Exception.Message);exit 1}
