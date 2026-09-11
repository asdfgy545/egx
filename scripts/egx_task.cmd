@echo off
rem Task Scheduler entry: egx_task.cmd pre|live|post  -> appends to data\logs\<cmd>_YYYY-MM-DD.log
cd /d C:\Users\capti\dev\egx
set PYTHONIOENCODING=utf-8
for /f %%d in ('powershell -NoProfile -Command "Get-Date -Format yyyy-MM-dd"') do set TODAY=%%d
echo ===== %date% %time% >> data\logs\%1_%TODAY%.log
"C:\Users\capti\AppData\Local\Microsoft\WinGet\Links\uv.exe" run --frozen python -m egx.run %1 >> data\logs\%1_%TODAY%.log 2>&1
