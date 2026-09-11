@echo off
rem Task Scheduler entry: egx_task.cmd pre|live|post  -> appends to data\logs\<cmd>_YYYY-MM-DD.log
rem On a non-zero exit, the tail of the log is sent to the owner's Telegram (egx.run alert).
cd /d C:\Users\capti\dev\egx
set PYTHONIOENCODING=utf-8
set UV="C:\Users\capti\AppData\Local\Microsoft\WinGet\Links\uv.exe"
for /f %%d in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set TODAY=%%d
echo ===== %date% %time% >> data\logs\%1_%TODAY%.log
%UV% run --frozen python -m egx.run %1 >> data\logs\%1_%TODAY%.log 2>&1
if errorlevel 1 %UV% run --frozen python -m egx.run alert --job %1 >> data\logs\%1_%TODAY%.log 2>&1
