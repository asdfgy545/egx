@echo off
rem Sun-Thu schedule, Windows clock = Egypt Standard Time (Cairo). Re-run to update; remove with uninstall_tasks.cmd.
set T=C:\Users\capti\dev\egx\scripts\egx_task.cmd
schtasks /Create /F /TN "EGX\pre"  /SC WEEKLY /D SUN,MON,TUE,WED,THU /ST 08:45 /TR "\"%T%\" pre"
schtasks /Create /F /TN "EGX\live" /SC WEEKLY /D SUN,MON,TUE,WED,THU /ST 10:00 /RI 2 /DU 04:32 /TR "\"%T%\" live"
schtasks /Create /F /TN "EGX\post" /SC WEEKLY /D SUN,MON,TUE,WED,THU /ST 15:00 /TR "\"%T%\" post"
