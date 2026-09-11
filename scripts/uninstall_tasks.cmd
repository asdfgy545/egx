@echo off
for %%t in (pre live post) do schtasks /Delete /F /TN "EGX\%%t"
