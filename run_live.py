"""Arranca el motor en vivo.

    python run_live.py            -> vigila el mercado cada día laborable (déjalo abierto)
    python run_live.py --demo     -> simula un día completo con datos sintéticos en segundos (para probar avisos)
"""
from __future__ import annotations

import argparse
import logging
import sys
from datetime import time

import pandas as pd
from dotenv import load_dotenv

load_dotenv()

from orb.config import load_settings, NY_TZ  # noqa: E402
from orb.live import LiveEngine  # noqa: E402
from orb import data as datamod  # noqa: E402


def run_demo(cfg, app) -> None:
    """Reproduce un día sintético acelerando el reloj."""
    full = {t: datamod.demo_data(t, 45, app.bar_minutes, seed=i + 7) for i, t in enumerate(app.tickers)}
    day = pd.Timestamp(full[app.tickers[0]].tz_convert(NY_TZ).index[-1].date())
    clock = {"now": pd.Timestamp(f"{day.date()} 09:15", tz=NY_TZ)}

    def now_fn():
        return clock["now"]

    def sleep_fn(secs):
        clock["now"] += pd.Timedelta(seconds=max(secs, 1))

    def fetch_today(t, bm):
        df = full[t]
        ny = df.tz_convert(NY_TZ)
        return df[(ny.index.date == day.date()) & (df.index < clock["now"].tz_convert("UTC"))]

    def fetch_history(t, days, bm, source="demo"):
        df = full[t]
        return df[df.tz_convert(NY_TZ).index.date < day.date()], "demo"

    app.execute_orders = False
    eng = LiveEngine(cfg, app, fetch_today=fetch_today, fetch_history=fetch_history,
                     now_fn=now_fn, sleep_fn=sleep_fn, history_source="demo")
    eng.run(stop_after_days=1)
    print("\nDemo terminada. Las señales están en el panel (pestaña 'En vivo').")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="simular un día con datos sintéticos")
    ap.add_argument("--until", help="hora NY HH:MM a la que terminar (ejecución por tramos en la nube)")
    ap.add_argument("--start-window", help="HH:MM-HH:MM hora NY: si se lanza fuera, termina (crons de GitHub en UTC)")
    ap.add_argument("--eod", action="store_true", help="tramo de cierre: cierra, resume el día y guarda el histórico")
    args = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", datefmt="%H:%M:%S")
    cfg, app = load_settings()
    if args.start_window:
        a, b = args.start_window.split("-")
        now_t = pd.Timestamp.now(tz=NY_TZ).time()
        if not (time(*map(int, a.split(":"))) <= now_t < time(*map(int, b.split(":")))):
            logging.info("Hora NY %s fuera de la ventana %s: este lanzamiento no toca hoy.",
                         now_t.strftime("%H:%M"), args.start_window)
            return

    if args.demo:
        run_demo(cfg, app)
        return

    broker = None
    if datamod.has_alpaca():
        try:
            from orb.broker import AlpacaBroker
            broker = AlpacaBroker(paper=app.paper_trading)
            logging.info(broker.account_summary())
        except Exception as e:
            logging.warning("Alpaca no disponible (%s). Se usarán solo avisos.", e)
    else:
        logging.warning("Sin claves de Alpaca en .env: datos de Yahoo (con retraso) y solo avisos.")
    if app.execute_orders and not app.paper_trading:
        logging.warning("⚠️  MODO REAL: se enviarán órdenes con dinero real.")
    eng = LiveEngine(cfg, app, broker=broker)
    if args.eod:
        eng.eod_session()
    elif args.until:
        h, m = args.until.split(":")
        eng.run(until=time(int(h), int(m)))
    else:
        eng.run()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)
