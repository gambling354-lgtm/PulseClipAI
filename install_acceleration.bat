@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  echo Run setup.bat first.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install "numpy>=1.26,<3"
if errorlevel 1 (
  echo NumPy install failed. The reference audio search still works in standard Python.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -c "import numpy; print('NumPy:', numpy.__version__)"
pause
