@echo off
title DataGrade
setlocal
cd /d "%~dp0"
py -3.11 -m backend.demo
if errorlevel 1 pause
endlocal
