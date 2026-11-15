"""Configuración de la estrategia ORB (Opening Range Breakout)."""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from datetime import time
import json
from pathlib import Path

NY_TZ = "America/New_York"
MARKET_OPEN = time(9, 30)
MARKET_CLOSE = time(16, 0)


@dataclass
class StrategyConfig:
    # Rango de apertura
    or_minutes: int = 15                 # 5, 15, 30 o 60
    # Entradas
    trigger: str = "close"               # "close" = cierre de vela fuera del rango, "tick" = en cuanto lo toca
    direction: str = "both"              # "both", "long", "short"
    entry_cutoff: str = "11:00"          # hora NY límite para entrar
    # Filtros
    use_range_filter: bool = False
    min_range_atr_pct: float = 10.0      # rango mínimo como % del ATR diario
    max_range_atr_pct: float = 60.0      # rango máximo como % del ATR diario
    use_volume_filter: bool = False
    volume_mult_pct: float = 100.0       # vol. vela de ruptura >= X% de la media del rango
    trend_filter: str = "none"           # "none", "vwap", "ema20"
    # Salidas
    stop_mode: str = "opposite"          # "opposite", "mid", "atr"
    stop_atr_mult: float = 2.0           # múltiplo del ATR(14) intradía si stop_mode="atr"
    rr: float = 2.0                      # objetivo = rr x riesgo (0 = sin objetivo fijo)
    use_trailing: bool = False
    trailing_r: float = 1.0              # distancia del trailing en múltiplos del riesgo inicial
    eod_flatten: str = "15:55"           # hora NY de cierre obligatorio
    # Riesgo y costes
    risk_per_trade: float = 2.0          # dinero arriesgado por operación
    fractional: bool = True              # permitir tamaños fraccionados
    commission_per_trade: float = 0.0    # comisión total ida+vuelta por operación
    # Contexto
    atr_days: int = 14
    rvol_days: int = 20

    @staticmethod
    def _hhmm(s: str) -> time:
        h, m = s.split(":")
        return time(int(h), int(m))

    @property
    def cutoff_time(self) -> time:
        return self._hhmm(self.entry_cutoff)

    @property
    def eod_time(self) -> time:
        return self._hhmm(self.eod_flatten)

    @property
    def or_end_time(self) -> time:
        total = 9 * 60 + 30 + int(self.or_minutes)
        return time(total // 60, total % 60)

    def validate(self) -> None:
        if self.or_minutes not in (1, 5, 15, 30, 60):
            raise ValueError("or_minutes debe ser 1, 5, 15, 30 o 60")
        if self.trigger not in ("close", "tick"):
            raise ValueError("trigger debe ser 'close' o 'tick'")
        if self.direction not in ("both", "long", "short"):
            raise ValueError("direction debe ser 'both', 'long' o 'short'")
        if self.trend_filter not in ("none", "vwap", "ema20"):
            raise ValueError("trend_filter debe ser 'none', 'vwap' o 'ema20'")
        if self.stop_mode not in ("opposite", "mid", "atr"):
            raise ValueError("stop_mode debe ser 'opposite', 'mid' o 'atr'")
        if self.rr <= 0 and not self.use_trailing:
            raise ValueError("Sin objetivo (rr=0) hace falta activar el trailing stop")
        if self.risk_per_trade <= 0:
            raise ValueError("risk_per_trade debe ser > 0")
        if self.cutoff_time <= self.or_end_time:
            raise ValueError("La hora límite de entrada debe ser posterior al fin del rango")

    def to_json(self) -> str:
        return json.dumps(asdict(self), ensure_ascii=False, indent=2)

    @classmethod
    def from_dict(cls, d: dict) -> "StrategyConfig":
        known = {k: v for k, v in d.items() if k in cls.__dataclass_fields__}
        return cls(**known)


@dataclass
class AppSettings:
    tickers: list[str] = field(default_factory=lambda: ["QQQ", "SPY"])
    bar_minutes: int = 1                 # tamaño de vela de los datos (1 o 5)
    paper_trading: bool = True           # ejecutar órdenes en la cuenta de prueba de Alpaca
    execute_orders: bool = False         # False = solo alertas
    min_one_share: bool = True           # si el tamaño sale < 1 acción, enviar 1 (el riesgo real será mayor)
    poll_seconds: int = 20               # cada cuánto mira el mercado el motor en vivo
    initial_capital: float = 1000.0


SETTINGS_PATH = Path(__file__).resolve().parent.parent / "data" / "settings.json"


def load_settings() -> tuple[StrategyConfig, AppSettings]:
    if SETTINGS_PATH.exists():
        d = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
        cfg = StrategyConfig.from_dict(d.get("strategy", {}))
        app_d = {k: v for k, v in d.get("app", {}).items() if k in AppSettings.__dataclass_fields__}
        return cfg, AppSettings(**app_d)
    return StrategyConfig(), AppSettings()


def save_settings(cfg: StrategyConfig, app: AppSettings) -> None:
    cfg.validate()
    SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps({"strategy": asdict(cfg), "app": asdict(app)},
                                        ensure_ascii=False, indent=2), encoding="utf-8")
