@echo off
setlocal
cd /d "%~dp0"
echo PulseClip AI - full optional local setup
echo Installs free Python/FFmpeg prerequisites, NumPy and faster-whisper.
echo Speech model files are downloaded only when speech is used.
call setup.bat
if errorlevel 1 goto fail
if not exist ".venv\Scripts\python.exe" (
  echo Python was installed or not found. Reopen this folder and run setup_full.bat again.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -c "from pulseclip.core import binary; print(binary('ffmpeg')); print(binary('ffprobe'))"
if errorlevel 1 (
  echo FFmpeg is still unavailable. Reopen the terminal or copy binaries into bin.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install "numpy>=1.26,<3" "faster-whisper>=1.1,<2"
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pulseclip --diagnose
if errorlevel 1 goto fail
echo Done. Run start.bat. OCR remains optional and requires Tesseract.
pause
exit /b 0
:fail
echo Optional setup did not complete. Basic setup remains usable without speech/NumPy.
pause
exit /b 1
