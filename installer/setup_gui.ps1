# User-initiated graphical installer. Does not send recordings or personal data.
Add-Type -AssemblyName System.Windows.Forms
Add-Type -AssemblyName System.Drawing
[Windows.Forms.Application]::EnableVisualStyles()
$ErrorActionPreference='Stop'
$installerDir=$PSScriptRoot
$root=Split-Path -Parent $installerDir
$logDir=Join-Path $env:LOCALAPPDATA 'PulseClipAI\install-logs'
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$token=[guid]::NewGuid().ToString('N')
$log=Join-Path $logDir ($token+'.log')
$result=Join-Path $logDir ($token+'.json')
$bg=[Drawing.Color]::FromArgb(19,15,28);$panel=[Drawing.Color]::FromArgb(34,27,48);$fg=[Drawing.Color]::FromArgb(245,240,255);$accent=[Drawing.Color]::FromArgb(128,73,223);$muted=[Drawing.Color]::FromArgb(183,167,206)
$form=New-Object Windows.Forms.Form
$form.Text='PulseClip AI • Установка';$form.Size=New-Object Drawing.Size(690,565);$form.MinimumSize=New-Object Drawing.Size(640,530);$form.StartPosition='CenterScreen';$form.BackColor=$bg;$form.ForeColor=$fg;$form.Font=New-Object Drawing.Font('Segoe UI',10)
try{$form.Icon=New-Object Drawing.Icon((Join-Path $PSScriptRoot 'pulseclip.ico'))}catch{}
function Label([string]$Text,[int]$X,[int]$Y,[int]$W,[int]$H,[int]$Size=10){
  $l=New-Object Windows.Forms.Label;$l.Text=$Text;$l.Location=New-Object Drawing.Point($X,$Y);$l.Size=New-Object Drawing.Size($W,$H);$l.ForeColor=$fg;$l.Font=New-Object Drawing.Font('Segoe UI',$Size);$form.Controls.Add($l);return $l
}
function Button([string]$Text,[int]$X,[int]$Y,[int]$W){
  $b=New-Object Windows.Forms.Button;$b.Text=$Text;$b.Location=New-Object Drawing.Point($X,$Y);$b.Size=New-Object Drawing.Size($W,42);$b.BackColor=$accent;$b.ForeColor=[Drawing.Color]::White;$b.FlatStyle='Flat';$b.FlatAppearance.BorderSize=0;$form.Controls.Add($b);return $b
}
[void](Label 'PulseClip AI' 24 20 600 38 24)
[void](Label 'STUDIO  •  v0.36.0  •  Windows 11 / x64' 26 65 600 26 10)
$desc=Label "Установщик проверит Python, FFmpeg, Tesseract и VLC, соберёт приложение и добавит ярлык. Потребуется интернет. Компоненты бесплатные; может появиться системный запрос UAC." 26 102 620 76 11
$speech=New-Object Windows.Forms.CheckBox;$speech.Text='Дополнительно: локальное распознавание речи (больше загрузок)';$speech.Location=New-Object Drawing.Point(26,186);$speech.Size=New-Object Drawing.Size(620,28);$speech.ForeColor=$fg;$form.Controls.Add($speech)
$prebuilt=Test-Path -LiteralPath (Join-Path $root 'app\PulseClipAI.exe')
if($prebuilt){$desc.Text='Готовая сборка Windows x64. Установщик проверит бесплатные FFmpeg, Tesseract и VLC. Компиляция и Python не требуются.';$speech.Text='Локальное распознавание речи включено в сборку';$speech.Checked=$true;$speech.Enabled=$false}
$status=Label 'Готов к установке'  26 222 620 27 11
$bar=New-Object Windows.Forms.ProgressBar;$bar.Location=New-Object Drawing.Point(26,254);$bar.Size=New-Object Drawing.Size(620,15);$bar.Anchor='Top,Left,Right';$bar.Minimum=0;$bar.Maximum=100;$form.Controls.Add($bar)
$text=New-Object Windows.Forms.TextBox;$text.Multiline=$true;$text.ReadOnly=$true;$text.ScrollBars='Vertical';$text.BackColor=$panel;$text.ForeColor=$muted;$text.Location=New-Object Drawing.Point(26,282);$text.Size=New-Object Drawing.Size(620,166);$text.Anchor='Top,Bottom,Left,Right';$form.Controls.Add($text)
$start=Button 'Установить' 26 462 175;$start.Anchor='Bottom,Left'
$open=Button 'Запустить приложение' 211 462 205;$open.Enabled=$false;$open.Anchor='Bottom,Left'
$logs=Button 'Открыть журнал' 426 462 220;$logs.Anchor='Bottom,Right';$logs.BackColor=$panel
$script:proc=$null;$script:installedExe=$null
$timer=New-Object Windows.Forms.Timer;$timer.Interval=350
$timer.Add_Tick({
  if(Test-Path -LiteralPath $log){
    try{
      $lines=Get-Content -LiteralPath $log -Tail 30 -Encoding UTF8
      $new=$lines -join [Environment]::NewLine
      if($text.Text -ne $new){$text.Text=$new;$text.SelectionStart=$text.TextLength;$text.ScrollToCaret()}
      $stage=@($lines | Where-Object {$_ -match 'STAGE (\d+) (.+)'}) | Select-Object -Last 1
      if($stage -match 'STAGE (\d+) (.+)'){$bar.Value=[Math]::Max($bar.Value,[Math]::Min(100,[int]$Matches[1]));$status.Text=$Matches[2]}
    }catch{}
  }
  if($script:proc -and $script:proc.HasExited){
    $timer.Stop();$start.Enabled=$true;$speech.Enabled=(-not $prebuilt)
    try{
      $r=Get-Content -LiteralPath $result -Raw -Encoding UTF8 | ConvertFrom-Json
      if($r.ok -and (Test-Path -LiteralPath $r.exe)){$script:installedExe=$r.exe;$status.Text='Готово! Приложение установлено.';$bar.Value=100;$open.Enabled=$true;$start.Text='Повторить установку'}
      else{$status.Text='Ошибка установки. Откройте журнал.';[Windows.Forms.MessageBox]::Show([string]$r.error,'PulseClip AI')|Out-Null}
    }catch{$status.Text='Установка завершилась без корректного результата. См. журнал.'}
    $script:proc.Dispose();$script:proc=$null
  }
})
$start.Add_Click({
  if($script:proc){return}
  $start.Enabled=$false;$speech.Enabled=$false;$open.Enabled=$false;$bar.Value=0;$status.Text='Подготовка…'
  try{
    # Paths supplied by the actual unpacked archive, not shell interpolation.
    $worker=Join-Path $installerDir 'setup_worker.ps1'
    $psi=New-Object Diagnostics.ProcessStartInfo
    $psi.FileName=Join-Path $PSHOME 'powershell.exe'
    $psi.Arguments='-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "'+$worker+'" -SourceRoot "'+$root+'" -LogFile "'+$log+'" -ResultFile "'+$result+'"'+$(if($speech.Checked){' -Speech'}else{''})
    $psi.UseShellExecute=$false;$psi.CreateNoWindow=$true;$psi.WorkingDirectory=$root
    if(Test-Path -LiteralPath $result){Remove-Item -LiteralPath $result -Force}
    if(Test-Path -LiteralPath $log){Remove-Item -LiteralPath $log -Force}
    $script:proc=[Diagnostics.Process]::Start($psi);$timer.Start()
  }catch{$status.Text='Не удалось запустить настройку: '+$_.Exception.Message;$start.Enabled=$true;$speech.Enabled=(-not $prebuilt)}
})
$open.Add_Click({if($script:installedExe){Start-Process -FilePath $script:installedExe -WorkingDirectory (Split-Path -Parent $script:installedExe)}})
$logs.Add_Click({if(Test-Path -LiteralPath $log){Start-Process notepad.exe -ArgumentList ('"'+$log+'"')}else{[Windows.Forms.MessageBox]::Show('Журнал появится после начала установки.')|Out-Null}})
$form.Add_FormClosing({param($sender,$event);if($script:proc -and -not $script:proc.HasExited){$event.Cancel=$true;[Windows.Forms.MessageBox]::Show('Дождитесь окончания установки, чтобы не оставить частично установленные компоненты.')|Out-Null}})
[void]$form.ShowDialog()
$timer.Dispose();$form.Dispose()
