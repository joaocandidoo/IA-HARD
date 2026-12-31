@echo off
chcp 65001 >nul
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Solicitando permissao de Administrador ^(UAC^) para controles Lenovo WMI e powercfg...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
cd /d "%~dp0.."

REM Encerra instancia anterior na porta 8765 e processos antigos do agent.web_server sem conflito
powershell -NoProfile -Command "Get-NetTCPConnection -LocalPort 8765 -State Listen -ErrorAction SilentlyContinue | Select-Object -ExpandProperty OwningProcess -Unique | Where-Object { $_ -gt 4 } | ForEach-Object { Stop-Process -Id $_ -Force -ErrorAction SilentlyContinue }; Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine -like '*agent.web_server*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }; Start-Sleep -Milliseconds 600"

echo ============================================================
echo   IA-HARD [ADMINISTRADOR] - Inicia em DRY-RUN seguro
echo   Desbloqueia leitura/controle Lenovo GameZone WMI e powercfg
echo   Painel Web: http://127.0.0.1:8765
echo ============================================================
start "" http://127.0.0.1:8765
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m agent.web_server %*
) else (
    py -m agent.web_server %*
)
pause
