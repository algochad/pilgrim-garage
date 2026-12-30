@echo off
rem Build Pilgrim Garage for Windows (PyInstaller one-folder; unsigned).
rem For an installer, compile scripts\installer_windows.iss with Inno Setup after this.
setlocal
cd /d "%~dp0\.."
set PY=python
if not "%PYTHON%"=="" set PY=%PYTHON%
%PY% -m PyInstaller --noconfirm --clean --windowed --name PilgrimGarage ^
  --icon assets\icon.ico ^
  --add-data "ui;ui" ^
  --add-data "vendor\poc;vendor\poc" ^
  --add-data "vendor\dl2-save-editor\IDs;vendor\dl2-save-editor\IDs" ^
  --add-data "vendor\dl2-save-editor\samples;vendor\dl2-save-editor\samples" ^
  --add-data "docs;docs" ^
  --add-data "LICENSE;." --add-data "NOTICE;." --add-data "CREDITS.md;." ^
  pilgrim_garage.py
if errorlevel 1 exit /b 1
copy README.md dist\PilgrimGarage\ >nul 2>nul
copy TESTING.md dist\PilgrimGarage\ >nul 2>nul
copy NOTICE dist\PilgrimGarage\ >nul 2>nul
copy CREDITS.md dist\PilgrimGarage\ >nul 2>nul
echo Built dist\PilgrimGarage\PilgrimGarage.exe (unsigned: SmartScreen -> More info -> Run anyway)
endlocal
