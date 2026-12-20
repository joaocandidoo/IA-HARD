@echo off
chcp 65001 >nul
cd /d "%~dp0.."
echo ============================================================
echo   Hardware Intelligence Studio - Painel de Relatorios
echo   URL: http://127.0.0.1:8788
echo   Gera relatorios constantes em HTML/PDF e Markdown em reports\
echo ============================================================
start "" http://127.0.0.1:8788
py -m reporter_app.reporter_server --interval 30
pause
