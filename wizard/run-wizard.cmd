@echo off
chcp 65001 >nul
setlocal
set PYTHONIOENCODING=utf-8
set PYTHONUTF8=1
title Мастер роутера Flint 2
cd /d "%~dp0"
echo Запускается мастер роутера Flint 2...
echo Проверяю Python 3.11+ (если нет — скачает и установит официальный Python с python.org)...
echo.
powershell.exe -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0run-wizard.ps1"
if errorlevel 1 (
 echo.
 echo Запуск не завершён. Сообщение об ошибке показано выше.
 pause
)
