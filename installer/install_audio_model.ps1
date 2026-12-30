$ErrorActionPreference = 'Stop'
$Root = Join-Path $env:LOCALAPPDATA 'PulseClipAI_Audio'
New-Item -ItemType Directory -Force $Root | Out-Null
Copy-Item (Join-Path $PSScriptRoot 'audio_model_runner.py') $Root -Force
$python = Join-Path $Root 'env\Scripts\python.exe'
if (!(Test-Path $python)) {
  $launcher = Get-Command py -ErrorAction SilentlyContinue
  if ($launcher) { & $launcher.Source -3.12 -m venv (Join-Path $Root 'env') }
  else {
    $basePython = Join-Path $env:LOCALAPPDATA 'Programs\Python\Python312\python.exe'
    if (!(Test-Path $basePython)) {
      Write-Host 'Python 3.12 is needed for the optional local model. Installing using WinGet.'
      & winget install --id Python.Python.3.12 --exact --source winget --accept-package-agreements --accept-source-agreements
      if ($LASTEXITCODE -ne 0 -or !(Test-Path $basePython)) { throw 'Python 3.12 x64 not found. Install from python.org and retry.' }
    }
    & $basePython -m venv (Join-Path $Root 'env')
  }
  if ($LASTEXITCODE -ne 0) { throw 'Python 3.12 x64 is needed. Run PulseClip setup first.' }
}
$choice = Read-Host 'Install CUDA 12.8 torch (RTX 50) [Y] or CPU [N]'
$index = if ($choice -match '^[Yy]') { 'https://download.pytorch.org/whl/cu128' } else { 'https://download.pytorch.org/whl/cpu' }
& $python -m pip install --upgrade pip
if ($LASTEXITCODE -ne 0) { throw 'pip failed' }
& $python -m pip install 'torch>=2.7,<3' --index-url $index
if ($LASTEXITCODE -ne 0) { throw 'Torch installation failed' }
& $python -m pip install 'transformers>=4.49,<5' safetensors numpy
if ($LASTEXITCODE -ne 0) { throw 'Model dependencies failed' }
& $python (Join-Path $Root 'audio_model_runner.py') install (Join-Path $Root 'model')
if ($LASTEXITCODE -ne 0) { throw 'AST model download failed' }
Write-Host 'Ready. Enable AST in PulseClip Studio settings. Inference is offline.'
