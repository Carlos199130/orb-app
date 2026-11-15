"""Fuentes de datos: Alpaca (recomendada), Yahoo Finance (solo días recientes) y demo sintética."""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd

from . import db
from .config import NY_TZ

COLS = ["open", "high", "low", "close", "volume"]


def alpaca_keys() -> tuple[str | None, str | None]:
    return os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")


def has_alpaca() -> bool:
    k, s = alpaca_keys()
    return bool(k and s and "xxxx" not in k)


# ───────────── Alpaca ─────────────
def fetch_alpaca(ticker: str, start: datetime, end: datetime, bar_minutes: int = 1) -> pd.DataFrame:
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame, TimeFrameUnit
    from alpaca.data.enums import DataFeed, Adjustment

    key, secret = alpaca_keys()
    client = StockHistoricalDataClient(key, secret)
    feed = DataFeed.SIP if os.getenv("ALPACA_FEED", "iex").lower() == "sip" else DataFeed.IEX
    req = StockBarsRequest(symbol_or_symbols=ticker, timeframe=TimeFrame(bar_minutes, TimeFrameUnit.Minute),
                           start=start, end=end, feed=feed, adjustment=Adjustment.SPLIT)
    bars = client.get_stock_bars(req).df
    if bars is None or bars.empty:
        return pd.DataFrame(columns=COLS)
    if isinstance(bars.index, pd.MultiIndex):
        bars = bars.xs(ticker, level=0)
    bars.index = pd.to_datetime(bars.index, utc=True)
    return bars[COLS].astype(float)


# ───────────── Yahoo ─────────────
def fetch_yahoo(ticker: str, days: int, bar_minutes: int = 5) -> pd.DataFrame:
    import yfinance as yf
    interval = f"{bar_minutes}m"
    max_days = 7 if bar_minutes == 1 else 59
    period = f"{min(days, max_days)}d"
    df = yf.download(ticker, period=period, interval=interval, prepost=False, progress=False, auto_adjust=False)
    if df is None or df.empty:
        return pd.DataFrame(columns=COLS)
    if isinstance(df.columns, pd.MultiIndex):
        df.columns = df.columns.get_level_values(0)
    df = df.rename(columns=str.lower)[COLS].astype(float)
    df.index = pd.to_datetime(df.index)
    if df.index.tz is None:
        df.index = df.index.tz_localize(NY_TZ)
    return df.tz_convert("UTC")


# ───────────── Demo ─────────────
def demo_data(ticker: str, days: int = 120, bar_minutes: int = 1, seed: int | None = None) -> pd.DataFrame:
    """Velas sintéticas realistas (volatilidad y volumen altos en la apertura). Solo para probar la app."""
    rng = np.random.default_rng(seed if seed is not None else abs(hash(ticker)) % (2**32))
    sessions = pd.bdate_range(end=pd.Timestamp.now(tz=NY_TZ).normalize() - pd.Timedelta(days=1), periods=days)
    price = 400.0 + rng.normal(0, 50)
    frames = []
    n = 390 // bar_minutes
    for d in sessions:
        idx = pd.date_range(d.tz_localize(None) + pd.Timedelta(hours=9, minutes=30), periods=n,
                            freq=f"{bar_minutes}min").tz_localize(NY_TZ)
        u = np.linspace(0, 1, n)
        vol_shape = 1 + 3 * np.exp(-u * 12) + 1.2 * np.exp(-(1 - u) * 10)
        sigma = 0.0009 * np.sqrt(bar_minutes) * vol_shape
        drift = rng.normal(0, 0.00004) * np.sqrt(bar_minutes)
        rets = rng.normal(drift, sigma)
        gap = rng.normal(0, 0.004)
        closes = price * (1 + gap) * np.cumprod(1 + rets)
        opens = np.r_[price * (1 + gap), closes[:-1]]
        spread = np.abs(rng.normal(0, sigma * 0.8)) * closes
        highs = np.maximum(opens, closes) + spread
        lows = np.minimum(opens, closes) - spread
        volume = (rng.lognormal(10, 0.4, n) * vol_shape * bar_minutes).round()
        frames.append(pd.DataFrame({"open": opens, "high": highs, "low": lows, "close": closes,
                                    "volume": volume}, index=idx))
        price = closes[-1]
    return pd.concat(frames).tz_convert("UTC")


# ───────────── API común ─────────────
def get_history(ticker: str, days: int, bar_minutes: int = 1, source: str = "auto") -> tuple[pd.DataFrame, str]:
    """Devuelve (velas en UTC, fuente usada). Usa la caché SQLite para Alpaca."""
    if source == "auto":
        source = "alpaca" if has_alpaca() else "yahoo"
    end = datetime.now(timezone.utc) - timedelta(minutes=16)  # el plan gratuito no da SIP de los últimos 15 min
    start = end - timedelta(days=int(days * 1.45) + 3)
    if source == "demo":
        return demo_data(ticker, days, bar_minutes), "demo"
    if source == "alpaca":
        cached = db.load_candles(ticker, bar_minutes, "alpaca", start, end)
        need_from = start
        if not cached.empty:
            first, last = cached.index[0], cached.index[-1]
            if first <= pd.Timestamp(start) + pd.Timedelta(days=4):
                need_from = (last + pd.Timedelta(minutes=bar_minutes)).to_pydatetime()
        fresh = fetch_alpaca(ticker, need_from, end, bar_minutes) if need_from < end else pd.DataFrame(columns=COLS)
        if not fresh.empty:
            db.save_candles(fresh, ticker, bar_minutes, "alpaca")
        df = pd.concat([cached, fresh])
        df = df[~df.index.duplicated(keep="last")].sort_index()
        return df[df.index >= pd.Timestamp(start)], "alpaca"
    if source == "yahoo":
        bm = bar_minutes if bar_minutes in (1, 5) else 5
        return fetch_yahoo(ticker, days, bm), "yahoo"
    raise ValueError(f"Fuente desconocida: {source}")


def get_today(ticker: str, bar_minutes: int = 1) -> pd.DataFrame:
    """Velas de hoy (vivo). Alpaca IEX en tiempo real; si no hay claves, Yahoo (con retraso)."""
    now_ny = pd.Timestamp.now(tz=NY_TZ)
    start = now_ny.normalize().tz_convert("UTC").to_pydatetime()
    if has_alpaca():
        os.environ.setdefault("ALPACA_FEED", "iex")
        prev = os.environ["ALPACA_FEED"]
        os.environ["ALPACA_FEED"] = "iex"  # tiempo real gratuito
        try:
            return fetch_alpaca(ticker, start, datetime.now(timezone.utc), bar_minutes)
        finally:
            os.environ["ALPACA_FEED"] = prev
    df = fetch_yahoo(ticker, 1, 1 if bar_minutes == 1 else 5)
    return df[df.index >= pd.Timestamp(start)]
