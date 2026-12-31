@echo off
chcp 65001 >nul
cd /d "%~dp0.."

powershell -NoProfile -Command "$running = Get-CimInstance Win32_Process | Where-Object { ($_.Name -eq 'python.exe' -or $_.Name -eq 'pythonw.exe') -and $_.CommandLine -like '*agent.web_server*' }; if ($running) { exit 0 }; try { $c = New-Object System.Net.Sockets.TcpClient('127.0.0.1', 8765); $c.Close(); exit 0 } catch { exit 1 }"
if %errorlevel% equ 0 (
    echo [IA-HARD] Servidor ja esta ativo em segundo plano. Abrindo painel...
    start "" http://127.0.0.1:8765
    exit /b 0
)

echo ============================================================
echo   IA-HARD - Painel Inteligente ^(Porta 8765^)
echo   URL: http://127.0.0.1:8765
echo ============================================================
start "" http://127.0.0.1:8765
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -m agent.web_server %*
) else (
    py -m agent.web_server %*
)
pause
