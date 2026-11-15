#!/bin/bash
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "Instalando por primera vez, tarda unos minutos..."
  python3 -m venv .venv && .venv/bin/pip install --upgrade pip && .venv/bin/pip install -r requirements.txt
fi
[ -f .env ] || cp .env.example .env
.venv/bin/python run_live.py > data/motor.log 2>&1 &
echo "Motor en marcha (registro en data/motor.log)"
(sleep 6; (open http://localhost:8501 || xdg-open http://localhost:8501) >/dev/null 2>&1) &
.venv/bin/python -m streamlit run app.py
