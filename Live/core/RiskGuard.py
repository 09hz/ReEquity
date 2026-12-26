from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass
class TradeIntent:
    symbol: str
    side: str
    quantity: float
    order_type: str = "MARKET"
    limit_price: Optional[float] = None
    reason: str = ""
    source: str = "manual"


@dataclass
class RiskDecision:
    approved: bool
    message: str
    intent: Optional[TradeIntent] = None


class RiskGuard:
    """Stateless per-order limits: symbol allow-list, quantity, notional, live switch.

    The guard sees one intent and a price, never the position book, so it
    cannot tell a short entry from the close of a long. Whether a SELL may open
    or add to a short is therefore decided where positions are known:
    ``PaperTradingService._validate_position_action`` (the Allow Shorts
    setting) and the paper-review policy, with ``PaperBroker`` doing the
    accounting.
    """

    def __init__(
        self,
        allowed_symbols: Optional[set[str]] = None,
        max_quantity: float = 1_000,
        max_notional: float = 25_000,
        live_trading_enabled: bool = False,
    ):
        self.allowed_symbols = allowed_symbols
        self.max_quantity = float(max_quantity)
        self.max_notional = float(max_notional)
        self.live_trading_enabled = bool(live_trading_enabled)

    def validate(
        self,
        intent: TradeIntent,
        last_price: Optional[float],
        mode: str = "simulated",
    ) -> RiskDecision:
        if intent is None:
            return RiskDecision(False, "No trade intent supplied.")

        symbol = str(intent.symbol or "").upper().strip()
        side = str(intent.side or "").upper().strip()
        order_type = str(intent.order_type or "MARKET").upper().strip()

        if not symbol:
            return RiskDecision(False, "Missing symbol.")

        if self.allowed_symbols is not None and symbol not in self.allowed_symbols:
            return RiskDecision(False, f"{symbol} is not in the allowed symbol list.")

        if side not in {"BUY", "SELL"}:
            return RiskDecision(False, f"Unsupported side: {side}")

        try:
            quantity = float(intent.quantity)
        except Exception:
            return RiskDecision(False, "Quantity must be numeric.")

        if quantity <= 0:
            return RiskDecision(False, "Quantity must be greater than zero.")

        if quantity > self.max_quantity:
            return RiskDecision(False, f"Quantity {quantity} exceeds max quantity {self.max_quantity}.")

        if order_type not in {"MARKET", "LIMIT"}:
            return RiskDecision(False, f"Unsupported order type: {order_type}")

        if order_type == "LIMIT" and intent.limit_price is None:
            return RiskDecision(False, "Limit order requires limit_price.")

        if last_price is None:
            return RiskDecision(False, "No last price available for notional check.")

        notional = quantity * self._notional_price(side, order_type, intent.limit_price, float(last_price))

        if notional > self.max_notional:
            return RiskDecision(False, f"Order notional ${notional:,.2f} exceeds max ${self.max_notional:,.2f}.")

        if mode == "live" and not self.live_trading_enabled:
            return RiskDecision(False, "Live trading is disabled.")

        clean_intent = TradeIntent(
            symbol=symbol,
            side=side,
            quantity=quantity,
            order_type=order_type,
            limit_price=float(intent.limit_price) if intent.limit_price is not None else None,
            reason=str(intent.reason or ""),
            source=str(intent.source or "manual"),
        )

        return RiskDecision(True, "Approved.", clean_intent)

    @staticmethod
    def _notional_price(side: str, order_type: str, limit_price, last_price: float) -> float:
        """The worst per-share price this order can fill at, for the notional cap.

        A MARKET order fills near ``last_price``. A LIMIT order does not: its
        limit is the bound. A LIMIT BUY never fills above its limit, whether it
        triggers now (fill <= limit) or later, so the limit is the honest cap.
        A LIMIT SELL never fills below its limit but can fill above it -- if
        the market is already through the limit it fills near ``last_price`` --
        so its bound is the higher of the two. ``last_price`` is the fallback
        when a limit price is absent.
        """
        if order_type != "LIMIT" or limit_price is None:
            return last_price
        limit = float(limit_price)
        if side == "SELL":
            return max(limit, last_price)
        return limit