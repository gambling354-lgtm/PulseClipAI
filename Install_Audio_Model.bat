@echo off
setlocal
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0installer\install_audio_model.ps1"
pause
