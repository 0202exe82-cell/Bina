@echo off
chcp 65001 >nul
cd /d "%~dp0"
title Обновление Бины
py -3.12 update_all.py
pause
