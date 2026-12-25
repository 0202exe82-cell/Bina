@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Electron для аватара Бины
rem Ставит Electron в папку electron рядом с Биной (в сборке — рядом с Bina.exe: запусти из той папки или скопируй electron туда)
set EL=%~dp0..\electron
if exist "%EL%\electron.exe" (
  echo Electron уже стоит: %EL%
  pause
  exit /b
)
echo Скачиваю Electron 33.2.1 (около 110 МБ) с GitHub...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ProgressPreference='SilentlyContinue'; $z=Join-Path $env:TEMP 'electron.zip'; Invoke-WebRequest -Uri 'https://github.com/electron/electron/releases/download/v33.2.1/electron-v33.2.1-win32-x64.zip' -OutFile $z; Expand-Archive -Force $z '%EL%'; Remove-Item $z"
if exist "%EL%\electron.exe" (echo Готово.) else (echo Не получилось скачать.)
pause
