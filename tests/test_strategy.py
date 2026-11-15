"""Pruebas de la lógica ORB con días construidos a mano.   pytest -q"""
import pandas as pd
import pytest

from orb.config import StrategyConfig, NY_TZ
from orb.indicators import add_intraday_indicators
from orb.strategy import simulate_day
from orb.backtest import run_backtest
from orb.data import demo_data


def make_day(path, date="2026-03-10", start="09:30", vol=1000.0):
    """path: lista de (open, high, low, close) por minuto desde las 09:30 NY."""
    idx = pd.date_range(f"{date} {start}", periods=len(path), freq="1min", tz=NY_TZ)
    df = pd.DataFrame(path, columns=["open", "high", "low", "close"], index=idx)
    df["volume"] = vol
    return add_intraday_indicators(df)


def flat(n, p=100.0):
    return [(p, p + 0.1, p - 0.1, p)] * n


def base_range():
    # 5 velas de rango 99-101
    return [(100, 101, 99, 100)] * 5


def test_long_target():
    cfg = StrategyConfig(or_minutes=5, rr=2.0, risk_per_trade=2.0)
    path = base_range() + [(100, 101.5, 100, 101.5)] + [(101.5, 107, 101.4, 106.8)] + flat(10, 106.8)
    r = simulate_day(make_day(path), cfg, "TST")
    t = r.trade
    assert r.or_high == 101 and r.or_low == 99
    assert t.direction == "long" and t.entry_price == 101.5 and t.initial_stop == 99
    assert t.target == pytest.approx(101.5 + 2 * 2.5)
    assert t.exit_reason == "Objetivo" and t.r_multiple == pytest.approx(2.0)
    assert t.pnl == pytest.approx(4.0)  # 2 de riesgo x 2R


def test_short_stop():
    cfg = StrategyConfig(or_minutes=5)
    path = base_range() + [(99.5, 99.5, 98.5, 98.5), (98.5, 101.2, 98.4, 100.9)] + flat(5)
    t = simulate_day(make_day(path), cfg, "TST").trade
    assert t.direction == "short" and t.exit_reason == "Stop loss" and t.r_multiple == pytest.approx(-1.0)


def test_gap_through_stop_exits_at_open():
    cfg = StrategyConfig(or_minutes=5)
    path = base_range() + [(100, 101.5, 100, 101.5), (98, 98.2, 97, 97.5)] + flat(3, 97.5)
    t = simulate_day(make_day(path), cfg, "TST").trade
    assert t.exit_price == 98 and t.r_multiple < -1


def test_eod_flatten():
    cfg = StrategyConfig(or_minutes=5, eod_flatten="09:50", entry_cutoff="09:45")
    path = base_range() + [(100, 101.5, 100, 101.5)] + flat(30, 101.8)
    t = simulate_day(make_day(path), cfg, "TST").trade
    assert t.exit_reason == "Cierre fin de día" and t.exit_time.strftime("%H:%M") == "09:50"


def test_no_signal_after_cutoff():
    cfg = StrategyConfig(or_minutes=5, entry_cutoff="09:40")
    path = base_range() + flat(10) + [(100, 102, 100, 102)] + flat(5, 102)
    r = simulate_day(make_day(path), cfg, "TST")
    assert r.status == "no_signal" and r.trade is None


def test_tick_trigger_enters_at_level():
    cfg = StrategyConfig(or_minutes=5, trigger="tick")
    path = base_range() + [(100.5, 101.3, 100.4, 100.6)] + flat(5, 100.6)
    t = simulate_day(make_day(path), cfg, "TST").trade
    assert t.entry_price == 101 and t.entry_time.strftime("%H:%M") == "09:35"


def test_direction_filter():
    cfg = StrategyConfig(or_minutes=5, direction="short")
    path = base_range() + [(100, 101.5, 100, 101.5)] + flat(5, 101.5)
    r = simulate_day(make_day(path), cfg, "TST")
    assert r.trade is None


def test_volume_filter_blocks():
    cfg = StrategyConfig(or_minutes=5, use_volume_filter=True, volume_mult_pct=150)
    path = base_range() + [(100, 101.5, 100, 101.5)] + flat(5, 101.5)
    r = simulate_day(make_day(path), cfg, "TST")  # mismo volumen en todas => no llega al 150%
    assert r.trade is None


def test_mid_stop_and_whole_shares():
    cfg = StrategyConfig(or_minutes=5, stop_mode="mid", fractional=False, risk_per_trade=2.0)
    path = base_range() + [(100, 101.5, 100, 101.5)] + flat(5, 101.5)
    t = simulate_day(make_day(path), cfg, "TST").trade
    assert t.initial_stop == 100 and t.qty == 1  # 2 / 1.5 = 1.33 -> 1


def test_whole_shares_too_small_is_filtered():
    cfg = StrategyConfig(or_minutes=5, fractional=False, risk_per_trade=1.0)
    path = base_range() + [(100, 101.5, 100, 101.5)] + flat(5, 101.5)
    r = simulate_day(make_day(path), cfg, "TST")
    assert r.status == "filtered" and r.trade is None


def test_trailing_stop_locks_profit():
    cfg = StrategyConfig(or_minutes=5, rr=0, use_trailing=True, trailing_r=1.0)
    up = [(101.5 + i, 102.5 + i, 101.4 + i, 102.5 + i) for i in range(6)]
    path = base_range() + [(100, 101.5, 100, 101.5)] + up + [(107, 107, 103, 103.5)] + flat(3, 103.5)
    t = simulate_day(make_day(path), cfg, "TST").trade
    assert t.exit_reason == "Trailing stop" and t.r_multiple > 0


def test_live_incomplete_day_keeps_position_open():
    cfg = StrategyConfig(or_minutes=5)
    path = base_range() + [(100, 101.5, 100, 101.5)] + flat(3, 101.6)
    r = simulate_day(make_day(path), cfg, "TST", complete=False)
    assert r.status == "open" and r.trade.is_open


def test_waiting_before_range_ends():
    cfg = StrategyConfig(or_minutes=15)
    r = simulate_day(make_day(base_range()), cfg, "TST", complete=False)
    assert r.status == "waiting"


def test_dst_open_is_0930_ny_all_year():
    # 9 de marzo 2026 (horario verano EE. UU.) y 5 de enero (invierno): el rango empieza 09:30 NY
    for date in ("2026-01-05", "2026-03-09"):
        cfg = StrategyConfig(or_minutes=5)
        path = base_range() + [(100, 101.5, 100, 101.5)] + flat(5, 101.5)
        day = make_day(path, date=date)
        utc = day.tz_convert("UTC")
        r = simulate_day(utc.tz_convert(NY_TZ), cfg, "TST")
        assert r.trade.entry_time.strftime("%H:%M") == "09:36"


def test_backtest_runs_on_demo():
    data = {"AAA": demo_data("AAA", 30, 1, seed=3), "BBB": demo_data("BBB", 30, 5, seed=4)}
    res = run_backtest(data, StrategyConfig(), 1000)
    assert res.metrics["dias_analizados"] == 30
    assert res.metrics["operaciones"] > 0
    assert len(res.equity) > 0 and {"win_rate", "profit_factor", "sharpe", "max_drawdown"} <= res.metrics.keys()


def test_config_validation():
    with pytest.raises(ValueError):
        StrategyConfig(rr=0, use_trailing=False).validate()
    with pytest.raises(ValueError):
        StrategyConfig(or_minutes=30, entry_cutoff="09:45").validate()
