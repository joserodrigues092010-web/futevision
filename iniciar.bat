@echo off
chcp 65001 >nul
title FuteVision
cd /d "%~dp0"

if not exist ".venv\Scripts\activate.bat" (
    echo A criar o ambiente virtual e a instalar dependencias...
    python -m venv .venv || (echo Python nao encontrado. Instala-o em python.org & pause & exit /b 1)
    call .venv\Scripts\activate.bat
    pip install -r requirements.txt
) else (
    call .venv\Scripts\activate.bat
    pip install -q -r requirements.txt
)

echo A iniciar o FuteVision em http://localhost:5000 ...
if exist ".tools\stripe\stripe.exe" if exist ".env" (
    findstr /R /C:"^STRIPE_SECRET_KEY=sk_" ".env" >nul
    if not errorlevel 1 (
        powershell -NoProfile -ExecutionPolicy Bypass -File "scripts\configure-stripe-webhook.ps1"
        if not errorlevel 1 (
            start "FuteVision Stripe Webhooks" /min cmd /k ""%~dp0.tools\stripe\stripe.exe" listen --skip-update --forward-to http://127.0.0.1:5000/api/stripe/webhook --events checkout.session.completed,customer.subscription.created,customer.subscription.updated,customer.subscription.deleted"
        ) else (
            echo Aviso: nao foi possivel ativar os webhooks locais do Stripe.
        )
    )
)
start "" cmd /c "timeout /t 3 >nul & start http://localhost:5000"
python server.py
pause
