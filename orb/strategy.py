"""Lógica ORB de un día. La usan igual el backtester y el motor en vivo."""
from __future__ import annotations

import math
from dataclasses import dataclass, field, asdict
from datetime import datetime, time
from typing import Optional

import numpy as np
import pandas as pd

from .config import StrategyConfig, MARKET_OPEN


@dataclass
class Trade:
    ticker: str
    date: str
    direction: str            # "long" / "short"
    entry_time: datetime
    entry_price: float
    initial_stop: float
    stop: float
    target: Optional[float]
    qty: float
    risk_per_share: float
    exit_time: Optional[datetime] = None
    exit_price: Optional[float] = None
    exit_reason: Optional[str] = None
    pnl: Optional[float] = None
    r_multiple: Optional[float] = None
    commission: float = 0.0

    @property
    def is_open(self) -> bool:
        return self.exit_price is None


@dataclass
class DayResult:
    ticker: str
    date: str
    status: str               # trade, open, no_signal, filtered, no_data, waiting
    reason: str = ""
    or_high: Optional[float] = None
    or_low: Optional[float] = None
    or_range: Optional[float] = None
    or_volume: Optional[float] = None
    or_avg_volume: Optional[float] = None
    rvol: Optional[float] = None
    atr_daily: Optional[float] = None
    range_atr_pct: Optional[float] = None
    trade: Optional[Trade] = None
    events: list = field(default_factory=list)

    def to_row(self) -> dict:
        d = {k: v for k, v in asdict(self).items() if k not in ("trade", "events")}
        return d


def _bar_delta(bars: pd.DataFrame) -> pd.Timedelta:
    if len(bars) < 2:
        return pd.Timedelta(minutes=1)
    diffs = pd.Series(bars.index).diff().dropna()
    return diffs.median()


def _f(x) -> Optional[float]:
    if x is None:
        return None
    try:
        if isinstance(x, float) and math.isnan(x):
            return None
    except TypeError:
        pass
    return float(x)


def opening_range(day: pd.DataFrame, cfg: StrategyConfig) -> Optional[dict]:
    """Máximo, mínimo y volumen del rango de apertura. None si aún no está completo."""
    t = day.index.time
    win = day[(t >= MARKET_OPEN) & (t < cfg.or_end_time)]
    after = day[t >= cfg.or_end_time]
    if win.empty or after.empty and not _range_closed_by_clock(day, cfg):
        return None
    return {
        "or_high": float(win["high"].max()),
        "or_low": float(win["low"].min()),
        "or_volume": float(win["volume"].sum()),
        "or_avg_volume": float(win["volume"].mean()),
        "n_bars": int(len(win)),
    }


def _range_closed_by_clock(day: pd.DataFrame, cfg: StrategyConfig) -> bool:
    """Para el motor en vivo: el rango está completo si la última vela termina en/tras el fin del rango."""
    if day.empty:
        return False
    last = day.index[-1] + _bar_delta(day)
    return last.time() >= cfg.or_end_time


def simulate_day(day: pd.DataFrame, cfg: StrategyConfig, ticker: str,
                 atr_daily: Optional[float] = None, avg_or_volume: Optional[float] = None,
                 complete: bool = True) -> DayResult:
    """Aplica la estrategia a las velas de UN día (índice en hora NY, con vwap/ema20/atr14).

    complete=True  -> el día está cerrado (backtest): la posición se cierra como tarde al final.
    complete=False -> día en curso (vivo): una posición puede quedar abierta.
    """
    date_str = str(day.index[0].date()) if len(day) else ""
    if day.empty:
        return DayResult(ticker, date_str, "no_data", "Sin velas")

    rng = opening_range(day, cfg)
    if rng is None:
        return DayResult(ticker, date_str, "waiting", "El rango de apertura aún no ha terminado")

    h, l = rng["or_high"], rng["or_low"]
    res = DayResult(
        ticker, date_str, "no_signal", "",
        or_high=h, or_low=l, or_range=h - l,
        or_volume=rng["or_volume"], or_avg_volume=rng["or_avg_volume"],
        atr_daily=_f(atr_daily),
    )
    if avg_or_volume and avg_or_volume > 0:
        res.rvol = rng["or_volume"] / avg_or_volume
    if res.atr_daily and res.atr_daily > 0:
        res.range_atr_pct = 100.0 * (h - l) / res.atr_daily

    if h - l <= 0:
        res.status, res.reason = "filtered", "Rango de apertura nulo"
        return res

    if cfg.use_range_filter and res.range_atr_pct is not None:
        if res.range_atr_pct < cfg.min_range_atr_pct:
            res.status, res.reason = "filtered", f"Rango {res.range_atr_pct:.0f}% del ATR < mínimo"
            return res
        if res.range_atr_pct > cfg.max_range_atr_pct:
            res.status, res.reason = "filtered", f"Rango {res.range_atr_pct:.0f}% del ATR > máximo"
            return res

    delta = _bar_delta(day)
    t = day.index.time
    positions = np.where((t >= cfg.or_end_time) & (t < cfg.cutoff_time))[0]
    trade: Optional[Trade] = None
    entry_pos = None
    rejected = []

    for pos in positions:
        bar = day.iloc[pos]
        side = None
        price = None
        if cfg.trigger == "close":
            if bar["close"] > h:
                side, price = "long", float(bar["close"])
            elif bar["close"] < l:
                side, price = "short", float(bar["close"])
            when = day.index[pos] + delta
        else:
            hit_up = bar["high"] >= h
            hit_dn = bar["low"] <= l
            if hit_up and hit_dn:
                # los dos lados en la misma vela: se toma el más cercano a la apertura
                if (bar["open"] - l) < (h - bar["open"]):
                    hit_up = False
                else:
                    hit_dn = False
            if hit_up:
                side, price = "long", float(max(bar["open"], h))
            elif hit_dn:
                side, price = "short", float(min(bar["open"], l))
            when = day.index[pos]
        if side is None:
            continue
        if cfg.direction != "both" and cfg.direction != side:
            rejected.append(f"{when:%H:%M} ruptura {side} descartada por dirección")
            continue
        if cfg.use_volume_filter:
            need = rng["or_avg_volume"] * cfg.volume_mult_pct / 100.0
            if bar["volume"] < need:
                rejected.append(f"{when:%H:%M} ruptura {side} sin volumen suficiente")
                continue
        if cfg.trend_filter != "none":
            ref = float(bar[cfg.trend_filter])
            ok = bar["close"] > ref if side == "long" else bar["close"] < ref
            if not ok:
                rejected.append(f"{when:%H:%M} ruptura {side} contra {cfg.trend_filter.upper()}")
                continue

        # Stop
        if cfg.stop_mode == "opposite":
            stop = l if side == "long" else h
        elif cfg.stop_mode == "mid":
            stop = (h + l) / 2.0
        else:
            dist = cfg.stop_atr_mult * float(bar["atr14"])
            stop = price - dist if side == "long" else price + dist
        risk_ps = price - stop if side == "long" else stop - price
        if risk_ps <= 0:
            rejected.append(f"{when:%H:%M} stop inválido (precio ya al otro lado)")
            continue
        qty = cfg.risk_per_trade / risk_ps
        if not cfg.fractional:
            qty = math.floor(qty)
        if qty <= 0:
            res.status = "filtered"
            res.reason = (f"Con {cfg.risk_per_trade} de riesgo y {risk_ps:.2f} de stop no llega a 1 unidad: "
                          "sube el riesgo o activa fraccionado")
            res.events = rejected
            return res
        target = None
        if cfg.rr > 0:
            target = price + cfg.rr * risk_ps if side == "long" else price - cfg.rr * risk_ps
        trade = Trade(ticker, date_str, side, when.to_pydatetime(), price, stop, stop, target,
                      float(qty), float(risk_ps), commission=cfg.commission_per_trade)
        entry_pos = pos
        break

    res.events = rejected
    if trade is None:
        if not complete and (len(day) == 0 or (day.index[-1] + delta).time() < cfg.cutoff_time):
            res.status, res.reason = "waiting", "Esperando ruptura"
        else:
            res.status = "no_signal"
            res.reason = rejected[-1] if rejected else "Sin ruptura antes de la hora límite"
        return res

    # Gestión de la posición
    _manage(day, trade, entry_pos, cfg, complete, delta)
    res.trade = trade
    res.status = "open" if trade.is_open else "trade"
    res.reason = "Posición abierta" if trade.is_open else trade.exit_reason
    return res


def _close(trade: Trade, when, price: float, reason: str) -> None:
    trade.exit_time = when.to_pydatetime() if hasattr(when, "to_pydatetime") else when
    trade.exit_price = float(price)
    trade.exit_reason = reason
    sign = 1 if trade.direction == "long" else -1
    move = (trade.exit_price - trade.entry_price) * sign
    trade.pnl = move * trade.qty - trade.commission
    trade.r_multiple = move / trade.risk_per_share


def _manage(day: pd.DataFrame, tr: Trade, entry_pos: int, cfg: StrategyConfig,
            complete: bool, delta: pd.Timedelta) -> None:
    long = tr.direction == "long"
    trail_dist = cfg.trailing_r * tr.risk_per_share
    extreme = tr.entry_price
    for pos in range(entry_pos + 1, len(day)):
        ts = day.index[pos]
        bar = day.iloc[pos]
        o, hi, lo = float(bar["open"]), float(bar["high"]), float(bar["low"])
        if ts.time() >= cfg.eod_time:
            _close(tr, ts, o, "Cierre fin de día")
            return
        moved = (tr.stop > tr.initial_stop) if long else (tr.stop < tr.initial_stop)
        sl_name = "Trailing stop" if moved else "Stop loss"
        if long:
            if o <= tr.stop:
                _close(tr, ts, o, sl_name); return
            if lo <= tr.stop:
                _close(tr, ts, tr.stop, sl_name); return
            if tr.target is not None and o >= tr.target:
                _close(tr, ts, o, "Objetivo"); return
            if tr.target is not None and hi >= tr.target:
                _close(tr, ts, tr.target, "Objetivo"); return
            extreme = max(extreme, hi)
            if cfg.use_trailing:
                tr.stop = max(tr.stop, extreme - trail_dist)
        else:
            if o >= tr.stop:
                _close(tr, ts, o, sl_name); return
            if hi >= tr.stop:
                _close(tr, ts, tr.stop, sl_name); return
            if tr.target is not None and o <= tr.target:
                _close(tr, ts, o, "Objetivo"); return
            if tr.target is not None and lo <= tr.target:
                _close(tr, ts, tr.target, "Objetivo"); return
            extreme = min(extreme, lo)
            if cfg.use_trailing:
                tr.stop = min(tr.stop, extreme + trail_dist)
    if complete:
        last_ts = day.index[-1] + delta
        _close(tr, last_ts, float(day.iloc[-1]["close"]), "Cierre fin de día")
