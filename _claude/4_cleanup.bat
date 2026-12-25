@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Уборка в папке Бины
py -3.12 update_all.py cleanup
pause
