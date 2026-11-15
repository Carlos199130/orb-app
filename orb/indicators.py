"""Indicadores: VWAP de sesión, EMA, ATR intradía y diario."""
from __future__ import annotations

import numpy as np
import pandas as pd

from .config import MARKET_OPEN, MARKET_CLOSE, NY_TZ


def to_ny(df: pd.DataFrame) -> pd.DataFrame:
    """Índice en hora de Nueva York (gestiona horario de verano solo)."""
    out = df.copy()
    if out.index.tz is None:
        out.index = out.index.tz_localize("UTC")
    out.index = out.index.tz_convert(NY_TZ)
    out = out.sort_index()
    out = out[~out.index.duplicated(keep="last")]
    return out


def regular_session(df: pd.DataFrame) -> pd.DataFrame:
    """Solo velas de la sesión regular 09:30-16:00 NY (índice = inicio de la vela)."""
    t = df.index.time
    mask = (t >= MARKET_OPEN) & (t < MARKET_CLOSE)
    return df[mask]


def add_intraday_indicators(df: pd.DataFrame) -> pd.DataFrame:
    """Añade vwap (por sesión), ema20 y atr14 intradía."""
    out = df.copy()
    day = out.index.date
    typical = (out["high"] + out["low"] + out["close"]) / 3.0
    pv = (typical * out["volume"]).groupby(day).cumsum()
    vv = out["volume"].groupby(day).cumsum()
    out["vwap"] = np.where(vv > 0, pv / vv.replace(0, np.nan), typical)
    out["ema20"] = out["close"].ewm(span=20, adjust=False).mean()
    prev_close = out["close"].shift(1)
    tr = pd.concat([
        out["high"] - out["low"],
        (out["high"] - prev_close).abs(),
        (out["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    out["atr14"] = tr.rolling(14, min_periods=1).mean()
    return out


def daily_bars(df: pd.DataFrame) -> pd.DataFrame:
    """Velas diarias a partir de las intradía (sesión regular)."""
    g = df.groupby(df.index.date)
    d = pd.DataFrame({
        "open": g["open"].first(),
        "high": g["high"].max(),
        "low": g["low"].min(),
        "close": g["close"].last(),
        "volume": g["volume"].sum(),
    })
    d.index = pd.to_datetime(d.index)
    return d


def daily_atr(daily: pd.DataFrame, n: int = 14) -> pd.Series:
    """ATR diario del DÍA ANTERIOR (sin mirar el futuro), indexado por fecha."""
    prev_close = daily["close"].shift(1)
    tr = pd.concat([
        daily["high"] - daily["low"],
        (daily["high"] - prev_close).abs(),
        (daily["low"] - prev_close).abs(),
    ], axis=1).max(axis=1)
    atr = tr.rolling(n, min_periods=max(2, n // 2)).mean()
    return atr.shift(1)
