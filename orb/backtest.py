"""Backtester ORB y métricas."""
from __future__ import annotations

from dataclasses import dataclass
import math

import numpy as np
import pandas as pd

from .config import StrategyConfig
from .indicators import to_ny, regular_session, add_intraday_indicators, daily_bars, daily_atr
from .strategy import simulate_day, DayResult, opening_range


def prepare(df: pd.DataFrame) -> pd.DataFrame:
    """Velas crudas (OHLCV) -> sesión regular NY con indicadores."""
    df = df[["open", "high", "low", "close", "volume"]].astype(float)
    df = regular_session(to_ny(df))
    return add_intraday_indicators(df)


def day_context(df: pd.DataFrame, cfg: StrategyConfig) -> pd.DataFrame:
    """Por fecha: ATR diario del día anterior y volumen medio del rango de días anteriores."""
    d = daily_bars(df)
    ctx = pd.DataFrame(index=d.index)
    ctx["atr_daily"] = daily_atr(d, cfg.atr_days)
    or_vols = {}
    for date, day in df.groupby(df.index.date):
        rng = opening_range(day, cfg)
        or_vols[pd.Timestamp(date)] = rng["or_volume"] if rng else np.nan
    s = pd.Series(or_vols).sort_index()
    ctx["avg_or_volume"] = s.rolling(cfg.rvol_days, min_periods=3).mean().shift(1)
    return ctx


def run_ticker(df_raw: pd.DataFrame, cfg: StrategyConfig, ticker: str) -> list[DayResult]:
    cfg.validate()
    df = prepare(df_raw)
    if df.empty:
        return []
    ctx = day_context(df, cfg)
    out = []
    for date, day in df.groupby(df.index.date):
        key = pd.Timestamp(date)
        atr = ctx["atr_daily"].get(key, np.nan)
        avgv = ctx["avg_or_volume"].get(key, np.nan)
        out.append(simulate_day(day, cfg, ticker,
                                atr_daily=None if pd.isna(atr) else float(atr),
                                avg_or_volume=None if pd.isna(avgv) else float(avgv),
                                complete=True))
    return out


@dataclass
class BacktestResult:
    trades: pd.DataFrame
    days: pd.DataFrame
    equity: pd.DataFrame
    metrics: dict


def run_backtest(data: dict[str, pd.DataFrame], cfg: StrategyConfig,
                 initial_capital: float = 1000.0) -> BacktestResult:
    days, trades = [], []
    for ticker, df in data.items():
        for r in run_ticker(df, cfg, ticker):
            days.append(r.to_row())
            if r.trade is not None and not r.trade.is_open:
                t = r.trade
                trades.append({
                    "ticker": t.ticker, "fecha": t.date, "direccion": t.direction,
                    "entrada_hora": t.entry_time, "entrada": t.entry_price,
                    "stop_inicial": t.initial_stop, "objetivo": t.target, "cantidad": t.qty,
                    "salida_hora": t.exit_time, "salida": t.exit_price, "motivo_salida": t.exit_reason,
                    "pnl": t.pnl, "r": t.r_multiple,
                })
    trades_df = pd.DataFrame(trades)
    days_df = pd.DataFrame(days)
    if not trades_df.empty:
        trades_df = trades_df.sort_values("salida_hora").reset_index(drop=True)
    equity = equity_curve(trades_df, initial_capital)
    metrics = compute_metrics(trades_df, equity, days_df, initial_capital)
    return BacktestResult(trades_df, days_df, equity, metrics)


def equity_curve(trades: pd.DataFrame, initial_capital: float) -> pd.DataFrame:
    if trades.empty:
        return pd.DataFrame(columns=["fecha", "pnl_dia", "equity", "drawdown"])
    daily = trades.groupby("fecha")["pnl"].sum().sort_index()
    eq = initial_capital + daily.cumsum()
    peak = np.maximum(eq.cummax(), initial_capital)
    out = pd.DataFrame({"fecha": pd.to_datetime(daily.index), "pnl_dia": daily.values,
                        "equity": eq.values, "drawdown": (eq - peak).values})
    return out.reset_index(drop=True)


def compute_metrics(trades: pd.DataFrame, equity: pd.DataFrame, days: pd.DataFrame,
                    initial_capital: float) -> dict:
    n_days = int(days["date"].nunique()) if not days.empty else 0
    if trades.empty:
        return {"operaciones": 0, "dias_analizados": n_days}
    pnl = trades["pnl"]
    wins, losses = pnl[pnl > 0], pnl[pnl < 0]
    gross_win, gross_loss = wins.sum(), -losses.sum()
    pf = gross_win / gross_loss if gross_loss > 0 else math.inf
    max_dd = float(equity["drawdown"].min()) if not equity.empty else 0.0
    peak_at_dd = (equity["equity"] - equity["drawdown"]).iloc[int(equity["drawdown"].idxmin())]
    max_dd_pct = 100.0 * max_dd / peak_at_dd if peak_at_dd else 0.0

    # Sharpe con rentabilidades diarias (días sin operación = 0) anualizado con 252
    all_dates = pd.to_datetime(sorted(days["date"].unique())) if not days.empty else equity["fecha"]
    daily_pnl = equity.set_index("fecha")["pnl_dia"].reindex(all_dates, fill_value=0.0)
    cap_before = initial_capital + daily_pnl.cumsum().shift(1, fill_value=0.0)
    rets = daily_pnl / cap_before
    sharpe = float(np.sqrt(252) * rets.mean() / rets.std()) if rets.std() > 0 else 0.0

    return {
        "operaciones": int(len(trades)),
        "dias_analizados": n_days,
        "win_rate": float(len(wins) / len(trades)),
        "profit_factor": float(pf),
        "pnl_total": float(pnl.sum()),
        "rentabilidad": float(pnl.sum() / initial_capital),
        "r_medio": float(trades["r"].mean()),
        "esperanza": float(pnl.mean()),
        "ganancia_media": float(wins.mean()) if len(wins) else 0.0,
        "perdida_media": float(losses.mean()) if len(losses) else 0.0,
        "max_drawdown": max_dd,
        "max_drawdown_pct": float(max_dd_pct),
        "sharpe": sharpe,
        "capital_final": float(initial_capital + pnl.sum()),
    }
