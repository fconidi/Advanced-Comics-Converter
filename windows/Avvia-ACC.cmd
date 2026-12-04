@echo off
setlocal
powershell.exe -NoLogo -NoProfile -STA -ExecutionPolicy Bypass -File "%~dp0Start-ACC.ps1"
set "acc_exit=%errorlevel%"
if not "%acc_exit%"=="0" pause
exit /b %acc_exit%
