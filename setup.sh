#!/usr/bin/env bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
echo "Pronto! Edita o .env e corre: source .venv/bin/activate && python server.py"
