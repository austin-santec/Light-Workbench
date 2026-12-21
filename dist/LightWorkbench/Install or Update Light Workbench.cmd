@echo off
setlocal
set "LWB_UPDATER=%~dp0Updater\Update-LightWorkbench.ps1"
if not exist "%LWB_UPDATER%" set "LWB_UPDATER=%~dp0tools\updater\Update-LightWorkbench.ps1"
if not exist "%LWB_UPDATER%" (
  echo The Light Workbench updater files are missing. Extract the complete installer ZIP first.
  pause
  exit /b 1
)
powershell.exe -NoProfile -ExecutionPolicy Bypass -STA -WindowStyle Hidden -File "%LWB_UPDATER%"
if errorlevel 1 pause
