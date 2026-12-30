param(
 [Parameter(Mandatory=$true)][string]$SourceRoot,
 [Parameter(Mandatory=$true)][string]$LogFile,
 [Parameter(Mandatory=$true)][string]$ResultFile,
 [switch]$Speech
)
$ErrorActionPreference='Stop'
$ProgressPreference='SilentlyContinue'
$env:PYTHONIOENCODING='utf-8'
$Version='0.36.0'
$Root=Join-Path $env:LOCALAPPDATA 'Programs\PulseClipAI'
$Data=Join-Path $env:LOCALAPPDATA 'PulseClipAI'
function Log([string]$Text) {
  Add-Content -LiteralPath $LogFile -Encoding UTF8 -Value ("[{0:HH:mm:ss}] {1}" -f (Get-Date),$Text)
}
function Stage([int]$Percent,[string]$Text) { Log ("STAGE {0} {1}" -f $Percent,$Text) }
function Update-Path {
  $machine=[Environment]::GetEnvironmentVariable('Path','Machine')
  $userPath=[Environment]::GetEnvironmentVariable('Path','User')
  $env:Path="$env:Path;$machine;$userPath;$env:LOCALAPPDATA\Microsoft\WinGet\Links"
}
function Run-Checked([string]$Exe,[string[]]$Arguments,[switch]$AllowFailure) {
  Log ("Выполняется: "+[IO.Path]::GetFileName($Exe)+" "+($Arguments -join ' '))
  $previous=$ErrorActionPreference
  try {
    $ErrorActionPreference='Continue'
    & $Exe @Arguments 2>&1 | ForEach-Object { Log ([string]$_) }
    $code=$LASTEXITCODE
  } finally { $ErrorActionPreference=$previous }
  if($code -ne 0 -and -not $AllowFailure) { throw "$Exe завершился с кодом $code" }
  return $code
}
function Find-Python {
  $candidates=@()
  $py=Get-Command py.exe -ErrorAction SilentlyContinue
  if($py) {
    $prev=$ErrorActionPreference
    try {
      $ErrorActionPreference='Continue'
      $resolved=& $py.Source -3.12 -c "import sys; print(sys.executable)" 2>$null
      if($LASTEXITCODE -eq 0 -and $resolved) {$candidates+=@($resolved)[-1]}
    } finally {$ErrorActionPreference=$prev}
  }
  $candidates+=@("$env:LOCALAPPDATA\Programs\Python\Python312\python.exe","$env:ProgramFiles\Python312\python.exe")
  foreach($key in @('HKCU:\Software\Python\PythonCore\3.12\InstallPath','HKLM:\Software\Python\PythonCore\3.12\InstallPath')) {
    if(Test-Path $key) {
      $base=(Get-Item $key).GetValue('')
      if($base){$candidates+=Join-Path $base 'python.exe'}
    }
  }
  foreach($p in $candidates) {
    if($p -and (Test-Path -LiteralPath $p -PathType Leaf)) {
      $prev=$ErrorActionPreference
      try {
        $ErrorActionPreference='Continue'
        & $p -c "import sys,struct,tkinter; assert sys.version_info[:2]==(3,12) and struct.calcsize('P')==8" 2>$null | Out-Null
        if($LASTEXITCODE -eq 0){return [string]$p}
      } finally {$ErrorActionPreference=$prev}
    }
  }
  return $null
}
function Find-Tool([string]$Name) {
  $candidates=@((Join-Path $SourceRoot ("bin\"+$Name+".exe")),("$env:LOCALAPPDATA\Microsoft\WinGet\Links\"+$Name+".exe"))
  if($Name -eq 'tesseract'){$candidates+=@("$env:ProgramFiles\Tesseract-OCR\tesseract.exe","$env:LOCALAPPDATA\Programs\Tesseract-OCR\tesseract.exe")}
  $cmd=Get-Command ($Name+'.exe') -ErrorAction SilentlyContinue
  if($cmd){$candidates+=$cmd.Source}
  if($Name -in @('ffmpeg','ffprobe','ffplay')){
    $pkgRoot=Join-Path $env:LOCALAPPDATA 'Microsoft\WinGet\Packages'
    if(Test-Path -LiteralPath $pkgRoot){
      foreach($pkg in (Get-ChildItem -LiteralPath $pkgRoot -Directory -ErrorAction SilentlyContinue | Where-Object {$_.Name -like 'Gyan.FFmpeg*'})){
        $candidates+=Join-Path $pkg.FullName ("bin\"+$Name+".exe")
        foreach($sub in (Get-ChildItem -LiteralPath $pkg.FullName -Directory -ErrorAction SilentlyContinue)){
          $candidates+=Join-Path $sub.FullName ("bin\"+$Name+".exe")
        }
      }
    }
  }
  foreach($p in $candidates) { if($p -and (Test-Path -LiteralPath $p -PathType Leaf)){return [string]$p} }
  return $null
}
function Find-VLC {
  $candidates=@("$env:ProgramW6432\VideoLAN\VLC\vlc.exe","$env:ProgramFiles\VideoLAN\VLC\vlc.exe","$env:LOCALAPPDATA\Programs\VideoLAN\VLC\vlc.exe")
  foreach($p in $candidates){
    $dir=Split-Path -Parent $p
    if((Test-Path -LiteralPath $p -PathType Leaf) -and (Test-Path -LiteralPath (Join-Path $dir 'libvlc.dll')) -and (Test-Path -LiteralPath (Join-Path $dir 'plugins'))){return $p}
  }
  return $null
}
function Install-Package([string]$Id) {
  $winget=Get-Command winget.exe -ErrorAction SilentlyContinue
  if(-not $winget){throw 'WinGet не найден. Установите App Installer из Microsoft Store, затем повторите настройку.'}
  [void](Run-Checked $winget.Source @('install','--id',$Id,'--exact','--source','winget','--silent','--accept-package-agreements','--accept-source-agreements','--disable-interactivity') -AllowFailure)
  Update-Path
}
function Write-Result($Object) {
  $tmp=$ResultFile+'.tmp'
  $Object | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $tmp -Encoding UTF8
  Move-Item -LiteralPath $tmp -Destination $ResultFile -Force
}
$mutex=New-Object Threading.Mutex($false,'Local\PulseClipAI_Installer')
$lock=$false
$stageDir=$null
try {
  $lock=$mutex.WaitOne(0)
  if(-not $lock){throw 'Другой установщик PulseClip AI уже работает.'}
  New-Item -ItemType Directory -Force -Path $Root,$Data | Out-Null
  $SourceRoot=[IO.Path]::GetFullPath($SourceRoot)
  $prebuilt=Join-Path $SourceRoot 'app'
  $isPrebuilt=(Test-Path -LiteralPath (Join-Path $prebuilt 'PulseClipAI.exe')) -and (Test-Path -LiteralPath (Join-Path $prebuilt 'PulseClipWorker.exe'))
  if(-not $isPrebuilt -and -not (Test-Path -LiteralPath (Join-Path $SourceRoot 'PulseClipAI.spec'))){throw 'Распакуйте архив полностью.'}
  Update-Path
  if(-not $isPrebuilt){
  Stage 5 'Проверка Python 3.12 x64'
  $python=Find-Python
  if(-not $python){Install-Package 'Python.Python.3.12';$python=Find-Python}
  if(-not $python){throw 'Python 3.12 x64 с Tcl/Tk не найден после установки.'}
  Log "Python: $python"
  } else {Stage 5 'Готовая сборка Windows x64; Python не требуется'}
  Stage 20 'Проверка FFmpeg, FFprobe, FFplay'
  if(-not (Find-Tool 'ffmpeg') -or -not (Find-Tool 'ffprobe') -or -not (Find-Tool 'ffplay')){Install-Package 'Gyan.FFmpeg'}
  $paths=@{}
  foreach($name in @('ffmpeg','ffprobe','ffplay')) {
    $p=Find-Tool $name
    if(-not $p){throw "$name не найден после установки FFmpeg."}
    $paths[$name]=$p
    [void](Run-Checked $p @('-version'))
  }
  Stage 35 'Проверка Tesseract OCR'
  $tess=Find-Tool 'tesseract'
  if(-not $tess){Install-Package 'UB-Mannheim.TesseractOCR';$tess=Find-Tool 'tesseract'}
  if(-not $tess){throw 'Tesseract OCR не найден после установки.'}
  $paths['tesseract']=$tess
  $langs=& $tess --list-langs
  if($LASTEXITCODE -ne 0 -or -not ($langs -contains 'eng')){throw 'Tesseract не содержит английские данные eng.traineddata.'}
  Stage 41 'Проверка встроенного VLC-плеера'
  try {
    $vlc=Find-VLC
    if(-not $vlc){Install-Package 'VideoLAN.VLC';$vlc=Find-VLC}
    if($vlc){$paths['vlc']=$vlc;Log "VLC: $vlc"}
    else{Log 'VLC не найден. Встроенный плеер недоступен; FFplay сохраняется как резерв.'}
  } catch {Log ("VLC: "+$_.Exception.Message+"; продолжение установки с резервным предпросмотром.")}
  $stageDir=Join-Path $Root ('staging-'+[guid]::NewGuid().ToString('N'))
  New-Item -ItemType Directory -Path $stageDir | Out-Null
  if($isPrebuilt){
    Stage 64 'Копирование готового приложения'
    $app=Join-Path $stageDir 'app'
    Copy-Item -LiteralPath $prebuilt -Destination $app -Recurse -Force
  }else{
  Stage 48 'Изолированное окружение и библиотека OCR'
  $venv=Join-Path $Root 'buildenv312'
  $vpy=Join-Path $venv 'Scripts\python.exe'
  if(-not (Test-Path -LiteralPath $vpy)){[void](Run-Checked $python @('-m','venv',$venv))}
  [void](Run-Checked $vpy @('-m','pip','install','--disable-pip-version-check','pyinstaller>=6.15,<7','numpy>=1.26,<3','websocket-client>=1.8,<2'))
  if($Speech){
    Stage 55 'Установка опционального faster-whisper'
    [void](Run-Checked $vpy @('-m','pip','install','--disable-pip-version-check','faster-whisper>=1.1,<2'))
  }
  Stage 64 'Сборка PulseClipAI.exe и PulseClipWorker.exe'
  $spec=Join-Path $SourceRoot 'PulseClipAI.spec'
  [void](Run-Checked $vpy @('-m','PyInstaller','--noconfirm','--clean','--workpath',(Join-Path $stageDir 'work'),'--distpath',(Join-Path $stageDir 'dist'),$spec))
  $app=Join-Path $stageDir 'dist\PulseClipAI'
  }
  $exe=Join-Path $app 'PulseClipAI.exe'
  $worker=Join-Path $app 'PulseClipWorker.exe'
  if(-not (Test-Path -LiteralPath $exe) -or -not (Test-Path -LiteralPath $worker)){throw 'Сборка не создала оба EXE.'}
  $paths | ConvertTo-Json | Set-Content -LiteralPath (Join-Path $app 'runtime_paths.json') -Encoding UTF8
  Stage 85 'Проверка собранного процесса и видеокарты'
  [void](Run-Checked $worker @('--packaged-self-test'))
  # Preserve older installations and data; versioned subfolders avoid replacing an active app.
  $versions=Join-Path $Root 'versions';New-Item -ItemType Directory -Force -Path $versions | Out-Null
  $dest=Join-Path $versions ($Version+'-'+(Get-Date -Format 'yyyyMMdd-HHmmss')+'-'+[guid]::NewGuid().ToString('N').Substring(0,6))
  Move-Item -LiteralPath $app -Destination $dest
  $exe=Join-Path $dest 'PulseClipAI.exe'
  Stage 94 'Ярлык на рабочем столе и в меню Пуск'
  $shell=New-Object -ComObject WScript.Shell
  $desktop=[Environment]::GetFolderPath('DesktopDirectory')
  $menu=Join-Path ([Environment]::GetFolderPath('StartMenu')) 'Programs'
  foreach($d in @($desktop,$menu)){
    if($d){New-Item -ItemType Directory -Force -Path $d | Out-Null
      $link=$shell.CreateShortcut((Join-Path $d 'PulseClip AI.lnk'))
      $link.TargetPath=$exe;$link.WorkingDirectory=$dest;$link.IconLocation=$exe+',0';$link.Description='PulseClip AI — локальный редактор игровых моментов';$link.Save()
    }
  }
  # Stable, human-readable installed version pointer. Does not touch history/settings.
  $exe | Set-Content -LiteralPath (Join-Path $Root 'current.txt') -Encoding UTF8
  # Register removal entry under the current user; remove application only.
  Copy-Item -LiteralPath (Join-Path $SourceRoot 'installer\rollback.ps1') -Destination (Join-Path $Root 'Rollback.ps1') -Force
  $uninstaller=Join-Path $Root 'Uninstall-PulseClip.ps1'
  Copy-Item -LiteralPath (Join-Path $SourceRoot 'installer\uninstall.ps1') -Destination $uninstaller -Force
  $key='HKCU:\Software\Microsoft\Windows\CurrentVersion\Uninstall\PulseClipAI'
  New-Item -Path $key -Force | Out-Null
  New-ItemProperty -Path $key -Name DisplayName -Value 'PulseClip AI' -Force | Out-Null
  New-ItemProperty -Path $key -Name DisplayVersion -Value $Version -Force | Out-Null
  New-ItemProperty -Path $key -Name Publisher -Value 'PulseClip AI' -Force | Out-Null
  New-ItemProperty -Path $key -Name DisplayIcon -Value $exe -Force | Out-Null
  New-ItemProperty -Path $key -Name InstallLocation -Value $Root -Force | Out-Null
  New-ItemProperty -Path $key -Name UninstallString -Value ('powershell.exe -NoProfile -ExecutionPolicy Bypass -File "'+$uninstaller+'"') -Force | Out-Null
  Stage 100 'Установка завершена'
  Write-Result @{ok=$true;exe=$exe;directory=$dest;version=$Version}
} catch {
  Log ("ОШИБКА: "+$_.Exception.Message)
  Write-Result @{ok=$false;error=$_.Exception.Message;log=$LogFile}
  exit 1
} finally {
  if($stageDir -and (Test-Path -LiteralPath $stageDir)){Remove-Item -LiteralPath $stageDir -Recurse -Force -ErrorAction SilentlyContinue}
  if($lock){$mutex.ReleaseMutex()};$mutex.Dispose()
}
