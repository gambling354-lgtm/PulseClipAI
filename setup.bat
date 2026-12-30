@echo off
setlocal
cd /d "%~dp0"
echo PulseClip AI - setup
where py >nul 2>nul
if errorlevel 1 goto pythonmissing
py -3.12 -c "import tkinter" >nul 2>nul
if errorlevel 1 goto pythonmissing
if not exist ".venv\Scripts\python.exe" py -3.12 -m venv .venv
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -c "import tkinter; print('Python and Tk OK')"
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install "websocket-client>=1.8,<2"
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -c "from pulseclip.core import binary; print(binary('ffmpeg')); print(binary('ffprobe'))" >nul 2>nul
if not errorlevel 1 goto done
where winget >nul 2>nul
if errorlevel 1 goto ffmissing
echo Installing FFmpeg via Windows Package Manager...
winget install --id Gyan.FFmpeg --exact --source winget --accept-package-agreements --accept-source-agreements
if errorlevel 1 goto ffmissing
echo FFmpeg installed. If launch cannot find it, reopen this folder or restart Explorer.
goto done
:pythonmissing
where winget >nul 2>nul
if errorlevel 1 goto manual
echo Installing Python 3.12 with Tkinter...
winget install --id Python.Python.3.12 --exact --source winget --accept-package-agreements --accept-source-agreements
echo Close this window and run setup.bat again after Python installation.
pause
exit /b
:manual
echo Install Python 3.12 x64 from python.org with Tcl/Tk and py launcher, then run setup.bat again.
pause
exit /b 1
:ffmissing
echo Install FFmpeg full build from ffmpeg.org/download.html or copy ffmpeg.exe ffprobe.exe ffplay.exe into the bin folder.
pause
exit /b 1
:done
echo Basic setup complete. For personal kill detection also run setup_ocr.bat.
echo Then run start.bat. Start_legacy.bat opens the previous advanced interface.
pause
exit /b 0
:fail
echo Setup failed. See errors above.
pause
exit /b 1
