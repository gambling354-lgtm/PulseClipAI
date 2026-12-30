@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -c "from pulseclip.core import binary; print(binary('tesseract'))" >nul 2>nul
if not errorlevel 1 goto check
where winget >nul 2>nul
if errorlevel 1 goto manual
echo Installing free Tesseract OCR for personal K/D/A detection.
winget install --id UB-Mannheim.TesseractOCR --exact --source winget --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto manual
:check
".venv\Scripts\python.exe" -c "from pulseclip.core import binary,run; print(run([binary('tesseract'),'--list-langs']).decode())"
if errorlevel 1 goto manual
echo Tesseract installed. English data 'eng' is required for digits.
".venv\Scripts\python.exe" -m pip install "numpy>=1.26,<3" "websocket-client>=1.8,<2"
if errorlevel 1 echo NumPy not installed; K/D/A OCR still works.
pause
exit /b 0
:manual
echo Install Tesseract OCR with English language data and add it to PATH.
echo Then run setup_ocr.bat again. Match JSON mode works without OCR.
pause
exit /b 1
