#!/usr/bin/env bash
# Termux / Linux:  bash ligar.sh
cd "$(dirname "$0")"
pip install -q -r requirements.txt 2>/dev/null || pip install -q flask requests
[ -f .env ] || { cp .env.exemplo .env; echo "Criei o .env — preencha as chaves e rode de novo."; exit 1; }
pkill -f "python main.py" 2>/dev/null
python main.py
