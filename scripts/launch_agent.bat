@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ============================================================
echo   Thermal AI Agent - Modo Seguro (Simulacao / Dry-Run)
echo   Painel Web: http://127.0.0.1:8765
echo ============================================================
start "" http://127.0.0.1:8765
py -m agent.web_server
pause
