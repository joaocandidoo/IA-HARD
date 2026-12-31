@echo off
setlocal
set "ROOT=%~dp0.."
set "PYTHONW=%ROOT%\.venv\Scripts\pythonw.exe"
set "LOG_DIR=%ROOT%\data"
set "LOG_FILE=%LOG_DIR%\ze_ui.log"

if not exist "%LOG_DIR%" mkdir "%LOG_DIR%"

powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and ($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine -like '*ze_assistant*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
timeout /t 2 /nobreak >nul

if not exist "%PYTHONW%" (
    echo [%date% %time%] ERRO: pythonw.exe nao encontrado em "%PYTHONW%" >> "%LOG_FILE%"
    exit /b 1
)

set "PYTHONUTF8=1"
echo [%date% %time%] Iniciando Ze Desktop (--live --ui)... >> "%LOG_FILE%"
start "Ze" /D "%ROOT%" "%PYTHONW%" -m ze_assistant.main --live --ui --log-file "%LOG_FILE%"
if errorlevel 1 (
    echo [%date% %time%] ERRO ao iniciar Ze com pythonw.exe (errorlevel=%errorlevel%) >> "%LOG_FILE%"
)
endlocal
