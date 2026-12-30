@echo off
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install "pyinstaller>=6.15,<7" "numpy>=1.26,<3" "websocket-client>=1.8,<2"
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean PulseClipAI.spec
if errorlevel 1 goto fail
"dist\PulseClipAI\PulseClipWorker.exe" --packaged-self-test
if errorlevel 1 goto fail
echo Build complete. Run dist\PulseClipAI\PulseClipAI.exe and keep the whole folder.
pause
exit /b 0
:fail
echo Build or validation failed. See log above.
pause
exit /b 1
