@echo off
cd /d "%~dp0"
if exist "download\TubeSave.exe" (
  start "" "download\TubeSave.exe"
) else if exist "dist\updated\TubeSave.exe" (
  start "" "dist\updated\TubeSave.exe"
) else if exist "dist\TubeSave.exe" (
  start "" "dist\TubeSave.exe"
) else (
  echo Сначала соберите приложение: build.bat
  pause
)
