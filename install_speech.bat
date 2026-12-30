@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install "faster-whisper>=1.1,<2"
if errorlevel 1 (
  echo Installation failed. See errors above.
  pause
  exit /b 1
)
echo Done. Enable speech in PulseClip settings. First analysis downloads a model.
echo If CUDA libraries are missing, the program retries on CPU.
pause
