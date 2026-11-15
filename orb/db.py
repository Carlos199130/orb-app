"""Base de datos SQLite: velas en caché, señales y operaciones del motor en vivo."""
from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

DB_PATH = Path(os.getenv("ORB_DB_PATH", Path(__file__).resolve().parent.parent / "data" / "orb.db"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS candles (
    ticker TEXT NOT NULL, bar_minutes INTEGER NOT NULL, source TEXT NOT NULL,
    ts TEXT NOT NULL, open REAL, high REAL, low REAL, close REAL, volume REAL,
    PRIMARY KEY (ticker, bar_minutes, source, ts)
);
CREATE TABLE IF NOT EXISTS signals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL, trade_date TEXT NOT NULL, ticker TEXT NOT NULL,
    kind TEXT NOT NULL, message TEXT NOT NULL, payload TEXT
);
CREATE TABLE IF NOT EXISTS live_trades (
    trade_date TEXT NOT NULL, ticker TEXT NOT NULL, direction TEXT, entry_time TEXT,
    entry_price REAL, stop REAL, target REAL, qty REAL, exit_time TEXT, exit_price REAL,
    exit_reason TEXT, pnl REAL, r REAL, order_id TEXT, mode TEXT,
    PRIMARY KEY (trade_date, ticker)
);
"""


def connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(DB_PATH, timeout=30)
    con.executescript(SCHEMA)
    return con


def save_candles(df: pd.DataFrame, ticker: str, bar_minutes: int, source: str) -> None:
    if df.empty:
        return
    idx = df.index.tz_convert("UTC") if df.index.tz is not None else df.index.tz_localize("UTC")
    rows = [(ticker, bar_minutes, source, ts.isoformat(), float(r.open), float(r.high), float(r.low),
             float(r.close), float(r.volume)) for ts, r in zip(idx, df.itertuples())]
    with connect() as con:
        con.executemany("INSERT OR REPLACE INTO candles VALUES (?,?,?,?,?,?,?,?,?)", rows)


def load_candles(ticker: str, bar_minutes: int, source: str, start: datetime, end: datetime) -> pd.DataFrame:
    with connect() as con:
        df = pd.read_sql_query(
            "SELECT ts, open, high, low, close, volume FROM candles WHERE ticker=? AND bar_minutes=? "
            "AND source=? AND ts>=? AND ts<? ORDER BY ts",
            con, params=(ticker, bar_minutes, source, _utc(start).isoformat(), _utc(end).isoformat()))
    if df.empty:
        return pd.DataFrame(columns=["open", "high", "low", "close", "volume"])
    df.index = pd.to_datetime(df.pop("ts"), utc=True)
    return df


def _utc(d: datetime) -> pd.Timestamp:
    ts = pd.Timestamp(d)
    return ts.tz_localize("UTC") if ts.tz is None else ts.tz_convert("UTC")


def log_signal(trade_date: str, ticker: str, kind: str, message: str, payload: dict | None = None) -> None:
    with connect() as con:
        con.execute("INSERT INTO signals (created_at, trade_date, ticker, kind, message, payload) VALUES (?,?,?,?,?,?)",
                    (datetime.now(timezone.utc).isoformat(), trade_date, ticker, kind, message,
                     json.dumps(payload or {}, default=str, ensure_ascii=False)))


def signals(limit: int = 200) -> pd.DataFrame:
    with connect() as con:
        return pd.read_sql_query("SELECT * FROM signals ORDER BY id DESC LIMIT ?", con, params=(limit,))


def upsert_live_trade(row: dict) -> None:
    cols = ["trade_date", "ticker", "direction", "entry_time", "entry_price", "stop", "target", "qty",
            "exit_time", "exit_price", "exit_reason", "pnl", "r", "order_id", "mode"]
    vals = [None if row.get(c) is None else str(row[c]) if c.endswith("time") else row.get(c) for c in cols]
    with connect() as con:
        con.execute(f"INSERT OR REPLACE INTO live_trades ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})", vals)


def live_trades() -> pd.DataFrame:
    with connect() as con:
        return pd.read_sql_query("SELECT * FROM live_trades ORDER BY trade_date DESC, ticker", con)
