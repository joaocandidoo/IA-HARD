@echo off
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -like '*ze_assistant*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
timeout /t 1 /nobreak >nul
start "Ze" /D "%~dp0.." "%~dp0..\.venv\Scripts\python.exe" -m ze_assistant.main --live