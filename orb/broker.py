"""Ejecución de órdenes en Alpaca (cuenta de prueba por defecto)."""
from __future__ import annotations

import logging
import math
import os
from dataclasses import dataclass
from typing import Optional

log = logging.getLogger("orb")


@dataclass
class OrderResult:
    ok: bool
    order_id: Optional[str]
    qty: float
    message: str


class AlpacaBroker:
    def __init__(self, paper: bool = True):
        from alpaca.trading.client import TradingClient
        key, secret = os.getenv("ALPACA_API_KEY"), os.getenv("ALPACA_SECRET_KEY")
        if not key or not secret:
            raise RuntimeError("Faltan ALPACA_API_KEY / ALPACA_SECRET_KEY en .env")
        self.paper = paper
        self.client = TradingClient(key, secret, paper=paper)

    def clock(self):
        return self.client.get_clock()

    def account_summary(self) -> str:
        a = self.client.get_account()
        return f"Cuenta {'PRUEBA' if self.paper else 'REAL'} · capital {a.equity} {a.currency} · poder de compra {a.buying_power}"

    @staticmethod
    def whole_qty(qty: float, min_one: bool) -> int:
        q = math.floor(qty)
        if q < 1 and min_one:
            q = 1
        return int(q)

    def bracket(self, ticker: str, side: str, qty: float, stop: float, target: Optional[float],
                trail_price: Optional[float] = None, min_one_share: bool = True) -> OrderResult:
        """Orden a mercado con stop y objetivo (bracket). Alpaca exige acciones enteras en brackets."""
        from alpaca.trading.requests import (MarketOrderRequest, TakeProfitRequest, StopLossRequest,
                                             TrailingStopOrderRequest)
        from alpaca.trading.enums import OrderSide, TimeInForce, OrderClass

        q = self.whole_qty(qty, min_one_share)
        if q < 1:
            return OrderResult(False, None, 0, f"Tamaño calculado {qty:.3f} < 1 acción: no se envía orden")
        o_side = OrderSide.BUY if side == "long" else OrderSide.SELL
        try:
            if target is not None:
                req = MarketOrderRequest(
                    symbol=ticker, qty=q, side=o_side, time_in_force=TimeInForce.DAY,
                    order_class=OrderClass.BRACKET,
                    take_profit=TakeProfitRequest(limit_price=round(target, 2)),
                    stop_loss=StopLossRequest(stop_price=round(stop, 2)))
                order = self.client.submit_order(req)
                return OrderResult(True, str(order.id), q, f"Bracket enviado: {q} {ticker}")
            # sin objetivo: entrada a mercado + trailing stop
            entry = self.client.submit_order(MarketOrderRequest(symbol=ticker, qty=q, side=o_side,
                                                                time_in_force=TimeInForce.DAY))
            exit_side = OrderSide.SELL if side == "long" else OrderSide.BUY
            self.client.submit_order(TrailingStopOrderRequest(symbol=ticker, qty=q, side=exit_side,
                                                              time_in_force=TimeInForce.DAY,
                                                              trail_price=round(trail_price or abs(stop), 2)))
            return OrderResult(True, str(entry.id), q, f"Entrada + trailing stop enviados: {q} {ticker}")
        except Exception as e:
            log.exception("Error enviando orden")
            return OrderResult(False, None, q, f"Error del broker: {e}")

    def flatten_all(self) -> str:
        try:
            self.client.cancel_orders()
            self.client.close_all_positions(cancel_orders=True)
            return "Órdenes canceladas y posiciones cerradas"
        except Exception as e:
            return f"Error cerrando posiciones: {e}"
