@echo off
cd /d "%~dp0"
if not exist .venv (
  echo Instalando por primera vez, tarda unos minutos...
  py -3 -m venv .venv || python -m venv .venv
  .venv\Scripts\python -m pip install --upgrade pip
  .venv\Scripts\python -m pip install -r requirements.txt
)
if not exist .env copy .env.example .env >nul
start "Motor ORB (no cerrar)" cmd /k ".venv\Scripts\python run_live.py"
start "" cmd /c "timeout /t 6 >nul & start http://localhost:8501"
.venv\Scripts\python -m streamlit run app.py
