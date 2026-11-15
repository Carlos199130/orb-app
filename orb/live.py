"""Motor en vivo: espera la apertura, calcula el rango, avisa de la propuesta y de la entrada,
envía órdenes (opcional, cuenta de prueba por defecto) y cierra todo antes del cierre."""
from __future__ import annotations

import logging
import time as _time
from datetime import datetime, time, timedelta
from typing import Callable, Optional

import numpy as np
import pandas as pd

from . import data as datamod, db
from .backtest import prepare
from .config import StrategyConfig, AppSettings, NY_TZ
from .indicators import daily_bars
from .notifier import notify, channels
from .strategy import simulate_day, opening_range, _bar_delta

log = logging.getLogger("orb")
MADRID = "Europe/Madrid"


def fmt(x: Optional[float], d: int = 2) -> str:
    return "–" if x is None or (isinstance(x, float) and np.isnan(x)) else f"{x:,.{d}f}"


def hm(ts, tz: str) -> str:
    return pd.Timestamp(ts).tz_convert(tz).strftime("%H:%M")


def both_times(ts) -> str:
    return f"{hm(ts, NY_TZ)} NY / {hm(ts, MADRID)} España"


def context_for_today(hist: pd.DataFrame, cfg: StrategyConfig) -> tuple[Optional[float], Optional[float]]:
    """ATR diario y volumen medio del rango con los días anteriores a hoy (hist ya preparado)."""
    if hist.empty:
        return None, None
    d = daily_bars(hist)
    prev_close = d["close"].shift(1)
    tr = pd.concat([d["high"] - d["low"], (d["high"] - prev_close).abs(), (d["low"] - prev_close).abs()],
                   axis=1).max(axis=1)
    atr = tr.tail(cfg.atr_days).mean() if len(tr) >= 2 else None
    vols = []
    for _, day in hist.groupby(hist.index.date):
        r = opening_range(day, cfg)
        if r:
            vols.append(r["or_volume"])
    avgv = float(np.mean(vols[-cfg.rvol_days:])) if len(vols) >= 3 else None
    return (float(atr) if atr is not None and not np.isnan(atr) else None), avgv


def proposal_levels(h: float, l: float, cfg: StrategyConfig, atr14: float) -> dict:
    out = {}
    for side, entry in (("long", h), ("short", l)):
        if cfg.stop_mode == "opposite":
            stop = l if side == "long" else h
        elif cfg.stop_mode == "mid":
            stop = (h + l) / 2
        else:
            stop = entry - cfg.stop_atr_mult * atr14 if side == "long" else entry + cfg.stop_atr_mult * atr14
        risk = abs(entry - stop)
        target = None
        if cfg.rr > 0:
            target = entry + cfg.rr * risk if side == "long" else entry - cfg.rr * risk
        qty = cfg.risk_per_trade / risk if risk > 0 else 0
        out[side] = {"entry": entry, "stop": stop, "target": target, "qty": qty, "risk": risk}
    return out


HISTORY_CSV = db.DB_PATH.parent / "historial.csv"


def _r4(x):
    return None if x is None else round(float(x), 4)


def append_history(rows: list[dict]) -> None:
    """Histórico diario en CSV (en la nube se guarda en el repositorio)."""
    if not rows:
        return
    new = pd.DataFrame(rows)
    if HISTORY_CSV.exists():
        old = pd.read_csv(HISTORY_CSV)
        keys = set(zip(new["fecha"].astype(str), new["ticker"]))
        old = old[[(str(f), t) not in keys for f, t in zip(old["fecha"], old["ticker"])]]
        new = pd.concat([old, new], ignore_index=True)
    HISTORY_CSV.parent.mkdir(parents=True, exist_ok=True)
    new.sort_values(["fecha", "ticker"]).to_csv(HISTORY_CSV, index=False)


class LiveEngine:
    def __init__(self, cfg: StrategyConfig, app: AppSettings,
                 fetch_today: Callable[[str, int], pd.DataFrame] = datamod.get_today,
                 fetch_history: Callable = datamod.get_history,
                 now_fn: Callable[[], pd.Timestamp] = lambda: pd.Timestamp.now(tz=NY_TZ),
                 sleep_fn: Callable[[float], None] = _time.sleep,
                 broker=None, history_source: str = "auto"):
        cfg.validate()
        self.cfg, self.app = cfg, app
        self.fetch_today, self.fetch_history = fetch_today, fetch_history
        self.now, self.sleep = now_fn, sleep_fn
        self.broker = broker
        self.history_source = history_source
        self.day: Optional[str] = None
        self.state: dict[str, dict] = {}
        self.ctx: dict[str, tuple] = {}
        self.hist: dict[str, pd.DataFrame] = {}
        self.closed_for_day = False

    # ───── preparación del día ─────
    def start_day(self, today: str, quiet: bool = False) -> None:
        self.day = today
        self.closed_for_day = False
        self.state = {t: {"range": False, "entry": False, "exit": False, "nosignal": False, "pnl": None}
                      for t in self.app.tickers}
        for t in self.app.tickers:
            try:
                raw, src = self.fetch_history(t, 40, self.app.bar_minutes, self.history_source)
                h = prepare(raw) if not raw.empty else raw
                h = h[h.index.date < pd.Timestamp(today).date()] if not h.empty else h
            except Exception as e:
                log.warning("Sin histórico para %s: %s", t, e)
                h = pd.DataFrame()
            self.hist[t] = h
            self.ctx[t] = context_for_today(h, self.cfg) if not h.empty else (None, None)
        mode = "solo avisos"
        if self.app.execute_orders and self.broker is not None:
            mode = "órdenes en cuenta " + ("de PRUEBA" if self.app.paper_trading else "REAL")
        msg = (f"🟡 ORB {today}: vigilando {', '.join(self.app.tickers)} · rango {self.cfg.or_minutes} min "
               f"· riesgo {fmt(self.cfg.risk_per_trade)} por operación · modo: {mode} · avisos: {', '.join(channels())}")
        if not quiet:
            notify(msg)
            db.log_signal(today, "*", "inicio", msg)

    # ───── un paso de vigilancia ─────
    def today_bars(self, ticker: str) -> pd.DataFrame:
        raw = self.fetch_today(ticker, self.app.bar_minutes)
        if raw is None or raw.empty:
            return pd.DataFrame()
        now = self.now()
        delta = pd.Timedelta(minutes=self.app.bar_minutes)
        raw = raw[raw.index + delta <= now.tz_convert("UTC")]  # solo velas cerradas
        if raw.empty:
            return raw
        hist_tail = self.hist.get(ticker, pd.DataFrame())
        cols = ["open", "high", "low", "close", "volume"]
        combo = pd.concat([hist_tail[cols].tail(60).tz_convert("UTC") if not hist_tail.empty else
                           pd.DataFrame(columns=cols), raw[cols]])
        p = prepare(combo)
        return p[p.index.date == pd.Timestamp(self.day).date()]

    def step(self) -> None:
        for t in self.app.tickers:
            st = self.state[t]
            if st["exit"] or st["nosignal"]:
                continue
            try:
                day = self.today_bars(t)
            except Exception as e:
                log.warning("Error leyendo %s: %s", t, e)
                continue
            if day.empty:
                continue
            atr, avgv = self.ctx.get(t, (None, None))
            r = simulate_day(day, self.cfg, t, atr_daily=atr, avg_or_volume=avgv, complete=False)
            if r.or_high is not None and not st["range"]:
                st["range"] = True
                self._announce_range(t, r, float(day["atr14"].iloc[-1]))
            if r.status == "filtered" and not st["nosignal"]:
                st["nosignal"] = True
                self._say(t, "filtro", f"⏸️ {t}: hoy no se opera · {r.reason}")
            elif r.status == "no_signal" and not st["nosignal"]:
                st["nosignal"] = True
                self._say(t, "sin_senal", f"⏸️ {t}: sin señal hoy · {r.reason}")
            if r.trade is not None and not st["entry"]:
                st["entry"] = True
                self._enter(t, r.trade)
            if r.trade is not None and not r.trade.is_open and not st["exit"]:
                st["exit"] = True
                st["pnl"] = r.trade.pnl
                self._exit(t, r.trade)

    def _say(self, t: str, kind: str, msg: str, payload: dict | None = None) -> None:
        notify(msg, payload)
        db.log_signal(self.day, t, kind, msg, payload)

    def _announce_range(self, t: str, r, atr14: float) -> None:
        lv = proposal_levels(r.or_high, r.or_low, self.cfg, atr14)
        trig = "una vela cierra" if self.cfg.trigger == "close" else "el precio toca"
        L, S = lv["long"], lv["short"]
        start = pd.Timestamp(f"{self.day} 09:30", tz=NY_TZ)
        end = pd.Timestamp(f"{self.day} {self.cfg.or_end_time:%H:%M}", tz=NY_TZ)
        extra = []
        if r.rvol is not None:
            extra.append(f"RVOL {r.rvol:.2f}")
        if r.range_atr_pct is not None:
            extra.append(f"{r.range_atr_pct:.0f}% del ATR diario")
        lines = [f"📊 {t} · rango {hm(start, NY_TZ)}–{hm(end, NY_TZ)} NY ({hm(start, MADRID)}–{hm(end, MADRID)} España)",
                 f"Máximo {fmt(r.or_high)} · Mínimo {fmt(r.or_low)} · Rango {fmt(r.or_range)}"
                 + (f" ({', '.join(extra)})" if extra else "")]
        if self.cfg.direction in ("both", "long"):
            lines.append(f"🟢 LARGO si {trig} por encima de {fmt(L['entry'])} → stop {fmt(L['stop'])}"
                         + (f" · objetivo ≈ {fmt(L['target'])}" if L["target"] else " · trailing stop")
                         + f" · tamaño ≈ {fmt(L['qty'], 3)}")
        if self.cfg.direction in ("both", "short"):
            lines.append(f"🔴 CORTO si {trig} por debajo de {fmt(S['entry'])} → stop {fmt(S['stop'])}"
                         + (f" · objetivo ≈ {fmt(S['target'])}" if S["target"] else " · trailing stop")
                         + f" · tamaño ≈ {fmt(S['qty'], 3)}")
        lines.append(f"Riesgo {fmt(self.cfg.risk_per_trade)} por operación · válido hasta {self.cfg.entry_cutoff} NY")
        self._say(t, "propuesta", "\n".join(lines), {"or_high": r.or_high, "or_low": r.or_low, "levels": lv})

    def _enter(self, t: str, tr) -> None:
        arrow = "🟢 LARGO" if tr.direction == "long" else "🔴 CORTO"
        msg = (f"🚀 SEÑAL {arrow} {t} a {fmt(tr.entry_price)} ({both_times(tr.entry_time)})\n"
               f"Stop {fmt(tr.stop)} · objetivo {fmt(tr.target) if tr.target else 'trailing'} · "
               f"tamaño {fmt(tr.qty, 3)} · riesgo {fmt(self.cfg.risk_per_trade)}")
        order_id, mode = None, "aviso"
        if self.app.execute_orders and self.broker is not None:
            res = self.broker.bracket(t, tr.direction, tr.qty, tr.stop, tr.target,
                                      trail_price=self.cfg.trailing_r * tr.risk_per_share,
                                      min_one_share=self.app.min_one_share)
            order_id = res.order_id
            mode = "prueba" if self.app.paper_trading else "real"
            msg += f"\n🧾 {res.message}"
            if res.ok and res.qty > tr.qty * 1.01:
                msg += f" (ojo: {res.qty} acciones → riesgo real ≈ {fmt(res.qty * tr.risk_per_share)})"
        self._say(t, "entrada", msg)
        db.upsert_live_trade({"trade_date": self.day, "ticker": t, "direction": tr.direction,
                              "entry_time": tr.entry_time, "entry_price": tr.entry_price, "stop": tr.stop,
                              "target": tr.target, "qty": tr.qty, "order_id": order_id, "mode": mode})

    def _exit(self, t: str, tr) -> None:
        icon = "✅" if tr.pnl > 0 else ("❌" if tr.pnl < 0 else "➖")
        msg = (f"{icon} {t} cerrada por {tr.exit_reason.lower()} a {fmt(tr.exit_price)} ({both_times(tr.exit_time)})\n"
               f"P&L simulado {tr.pnl:+.2f} ({tr.r_multiple:+.2f}R)")
        self._say(t, "salida", msg)
        db.upsert_live_trade({"trade_date": self.day, "ticker": t, "direction": tr.direction,
                              "entry_time": tr.entry_time, "entry_price": tr.entry_price, "stop": tr.initial_stop,
                              "target": tr.target, "qty": tr.qty, "exit_time": tr.exit_time,
                              "exit_price": tr.exit_price, "exit_reason": tr.exit_reason, "pnl": tr.pnl,
                              "r": tr.r_multiple, "mode": "simulado"})

    def end_of_day(self) -> None:
        if self.closed_for_day:
            return
        self.closed_for_day = True
        for t, st in self.state.items():  # cerrar en simulación lo que siga abierto
            if st["entry"] and not st["exit"]:
                try:
                    day = self.today_bars(t)
                    atr, avgv = self.ctx.get(t, (None, None))
                    r = simulate_day(day, self.cfg, t, atr_daily=atr, avg_or_volume=avgv, complete=True)
                    if r.trade is not None and not r.trade.is_open:
                        st["exit"], st["pnl"] = True, r.trade.pnl
                        self._exit(t, r.trade)
                except Exception as e:
                    log.warning("No se pudo cerrar %s en simulación: %s", t, e)
        if self.app.execute_orders and self.broker is not None:
            self._say("*", "cierre", f"🔒 {self.broker.flatten_all()}")
        parts = []
        total = 0.0
        for t, st in self.state.items():
            if st["pnl"] is not None:
                parts.append(f"{t} {st['pnl']:+.2f}")
                total += st["pnl"]
            elif st["entry"]:
                parts.append(f"{t} abierta")
            else:
                parts.append(f"{t} sin operación")
        self._say("*", "resumen", f"📒 Resumen {self.day}: " + " · ".join(parts) + f" · total {total:+.2f}")

    # ───── cierre del día como proceso aparte (nube) ─────
    def eod_session(self) -> None:
        """Se lanza hacia las 15:50 NY: espera al cierre obligatorio, cierra posiciones (si opera),
        calcula el resultado de cada activo con la jornada completa, envía el resumen y guarda el histórico."""
        now = self.now()
        if not (time(15, 0) <= now.time() < time(18, 0)) or now.weekday() >= 5:
            log.info("Fuera del horario de cierre en NY (%s): nada que hacer.", now.strftime("%H:%M"))
            return
        today = str(now.date())
        if HISTORY_CSV.exists() and today in set(pd.read_csv(HISTORY_CSV)["fecha"].astype(str)):
            log.info("El resumen de %s ya está hecho.", today)
            return
        self.start_day(today, quiet=True)
        self._sleep_until(now.normalize() + pd.Timedelta(hours=self.cfg.eod_time.hour,
                                                         minutes=self.cfg.eod_time.minute, seconds=5))
        if self.app.execute_orders and self.broker is not None:
            self._say("*", "cierre", f"🔒 {self.broker.flatten_all()}")
        rows, parts, total = [], [], 0.0
        for t in self.app.tickers:
            try:
                day = self.today_bars(t)
            except Exception as e:
                parts.append(f"{t} sin datos ({e})")
                continue
            if day.empty:
                parts.append(f"{t} sin datos (¿festivo?)")
                continue
            atr, avgv = self.ctx.get(t, (None, None))
            r = simulate_day(day, self.cfg, t, atr_daily=atr, avg_or_volume=avgv, complete=True)
            tr = r.trade
            if tr is None:
                parts.append(f"{t} sin operación ({r.reason})")
                rows.append({"fecha": today, "ticker": t, "resultado": "sin operación", "motivo": r.reason,
                             "or_max": _r4(r.or_high), "or_min": _r4(r.or_low)})
                continue
            total += tr.pnl
            parts.append(f"{t} {'largo' if tr.direction == 'long' else 'corto'} {tr.pnl:+.2f} ({tr.r_multiple:+.2f}R, "
                         f"{tr.exit_reason.lower()})")
            rows.append({"fecha": today, "ticker": t, "resultado": "operación", "direccion": tr.direction,
                         "entrada_hora_ny": hm(tr.entry_time, NY_TZ), "entrada": round(tr.entry_price, 4),
                         "stop": round(tr.initial_stop, 4), "objetivo": None if tr.target is None else round(tr.target, 4),
                         "cantidad": round(tr.qty, 4), "salida_hora_ny": hm(tr.exit_time, NY_TZ),
                         "salida": round(tr.exit_price, 4), "motivo": tr.exit_reason, "pnl": round(tr.pnl, 2),
                         "r": round(tr.r_multiple, 2), "or_max": _r4(r.or_high), "or_min": _r4(r.or_low)})
        self._say("*", "resumen", f"📒 Resumen {today}: " + " · ".join(parts) + f" · total {total:+.2f}")
        append_history(rows)

    # ───── bucle principal ─────
    def market_open_today(self, now: pd.Timestamp) -> bool:
        if now.weekday() >= 5:
            return False
        if self.broker is not None:
            try:
                c = self.broker.clock()
                nxt = pd.Timestamp(c.next_open).tz_convert(NY_TZ)
                return bool(c.is_open) or nxt.date() == now.date()
            except Exception as e:
                log.warning("No se pudo consultar el calendario de Alpaca: %s", e)
        return True

    def run(self, stop_after_days: Optional[int] = None, until: Optional[time] = None) -> None:
        """until: hora NY a la que el proceso termina (para ejecutarlo por tramos en la nube)."""
        days_done = 0
        self._until = None
        while True:
            now = self.now()
            if until is not None:
                self._until = now.normalize() + pd.Timedelta(hours=until.hour, minutes=until.minute)
                if now >= self._until:
                    log.info("Hora de fin alcanzada (%s NY): el proceso termina.", until.strftime("%H:%M"))
                    return
            open_t = now.normalize() + pd.Timedelta(hours=9, minutes=30)
            eod_t = now.normalize() + pd.Timedelta(hours=self.cfg.eod_time.hour, minutes=self.cfg.eod_time.minute)
            close_t = now.normalize() + pd.Timedelta(hours=16, minutes=5)
            today = str(now.date())
            if now >= close_t or not self.market_open_today(now):
                if self.day == today and not self.closed_for_day:
                    self.end_of_day()
                if self.day == today:
                    days_done += 1
                    if stop_after_days and days_done >= stop_after_days:
                        return
                self._sleep_until(self._next_session_start(now))
                continue
            if now < open_t - pd.Timedelta(minutes=10):
                self._sleep_until(open_t - pd.Timedelta(minutes=10))
                continue
            if self.day != today:
                self.start_day(today)
            if now < open_t + pd.Timedelta(minutes=self.cfg.or_minutes):
                self._sleep_until(min(open_t + pd.Timedelta(minutes=self.cfg.or_minutes, seconds=5),
                                      now + pd.Timedelta(seconds=self.app.poll_seconds)))
                continue
            self.step()
            if now >= eod_t:
                self.end_of_day()
                self._sleep_until(close_t)
                continue
            self.sleep(self.app.poll_seconds)

    def _next_session_start(self, now: pd.Timestamp) -> pd.Timestamp:
        d = now.normalize() + pd.Timedelta(days=1)
        while d.weekday() >= 5:
            d += pd.Timedelta(days=1)
        return d + pd.Timedelta(hours=9, minutes=20)

    def _sleep_until(self, when: pd.Timestamp) -> None:
        if getattr(self, "_until", None) is not None:
            when = min(when, self._until)
        secs = (when - self.now()).total_seconds()
        if secs > 120:
            log.info("Esperando hasta %s (%s España)", when.strftime("%Y-%m-%d %H:%M NY"),
                     when.tz_convert(MADRID).strftime("%H:%M"))
        if secs > 0:
            self.sleep(secs)
