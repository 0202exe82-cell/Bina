@echo off
chcp 65001 >nul
cd /d "%~dp0"
rem Сборка Bina.exe: окружение, зависимости, PyInstaller. Нужен интернет и Python 3.12 (или 3.10-3.13).
set "PYCMD="
py -3.12 --version >nul 2>&1 && set "PYCMD=py -3.12"
if not defined PYCMD py -3 --version >nul 2>&1 && set "PYCMD=py -3"
if not defined PYCMD python --version >nul 2>&1 && set "PYCMD=python"
if not defined PYCMD (
  echo Не найден Python. Установите Python 3.12 с https://www.python.org/downloads/ и запустите снова.
  pause
  exit /b 1
)
echo Использую: %PYCMD%
%PYCMD% build_exe.py %*
echo.
pause
