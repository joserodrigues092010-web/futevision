@echo off
chcp 65001 >nul
title FuteVision - Criar senha de administrador
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
    echo O ambiente virtual ainda nao existe.
    echo Abre primeiro iniciar.bat e tenta novamente.
    pause
    exit /b 1
)

.venv\Scripts\python.exe scripts\create_admin_password.py
if errorlevel 1 (
    echo.
    echo Nao foi possivel criar o hash.
    pause
    exit /b 1
)

echo.
echo Copia a linha ADMIN_PASSWORD_HASH apresentada acima para o ficheiro .env.
pause
