@echo off
python -m venv .venv
call .venv\Scripts\activate
pip install -r requirements.txt
echo Pronto! Edita o .env e corre: .venv\Scripts\activate ^&^& python server.py
