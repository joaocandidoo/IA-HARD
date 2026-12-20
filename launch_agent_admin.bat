@echo off
chcp 65001 >nul
:: Eleva via UAC padrao do Windows para liberar controle Lenovo WMI SmartFan e powercfg
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo Solicitando permissao de Administrador ^(UAC^) para controles Lenovo WMI e powercfg...
    powershell -NoProfile -Command "Start-Process -FilePath '%~f0' -Verb RunAs"
    exit /b
)
cd /d "%~dp0"
echo ============================================================
echo   Thermal AI Agent [ADMINISTRADOR] - Inicia em DRY-RUN seguro
echo   Desbloqueia leitura/controle Lenovo GameZone WMI e powercfg
echo   Painel Web: http://127.0.0.1:8765
echo ============================================================
start "" http://127.0.0.1:8765
py -m agent.web_server
pause
