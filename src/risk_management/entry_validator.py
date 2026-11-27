"""
Entry zone validator module
Validates entry price zones and determines optimal order execution.

For exact-entry signals (``entry_min == entry_max``), we treat the range between
the posted entry and SL as the "direct execution" window:

- BUY: if current ask is between SL and entry, buy immediately at market.
- SELL: if current bid is between entry and SL, sell immediately at market.

If price has not yet reached the exact entry, place the usual pending order at
that exact entry price. If price is already at or beyond the stop, reject the
signal as invalid for a new entry.
"""
from dataclasses import dataclass
from typing import Optional, Dict, Any
from enum import Enum
import time
import MetaTrader5 as mt5

from src.mt5_prices import current_price_for_action
from src.mt5_symbols import resolve_broker_symbol

_PRICE_RETRY_ATTEMPTS = 4
_PRICE_RETRY_DELAY_SEC = 0.75


def _tick_bid_ask(
    tick: Any, symbol_info: Any
) -> tuple[Optional[float], Optional[float]]:
    """Return (bid, ask) when MT5 provides them; either side may be None."""
    bid, _ = current_price_for_action("SELL", tick, symbol_info)
    ask, _ = current_price_for_action("BUY", tick, symbol_info)
    return bid, ask


def _current_price_with_retry(action: str, symbol: str) -> tuple[Optional[float], str, Any, Any]:
    """
    Best-effort market quote retrieval with short retries for transient MT5 no-tick windows.
    Returns (current_price, price_source, tick, symbol_info).
    """
    last_tick = None
    last_info = None
    last_source = "unavailable"

    for attempt in range(_PRICE_RETRY_ATTEMPTS):
        tick = mt5.symbol_info_tick(symbol)
        symbol_info = mt5.symbol_info(symbol)
        current_price, price_source = current_price_for_action(action, tick, symbol_info)
        if current_price is not None:
            return current_price, price_source, tick, symbol_info
        last_tick = tick
        last_info = symbol_info
        last_source = price_source
        if attempt < _PRICE_RETRY_ATTEMPTS - 1:
            time.sleep(_PRICE_RETRY_DELAY_SEC)

    return None, last_source, last_tick, last_info


class OrderType(Enum):
    """Order execution types"""
    MARKET = "MARKET"           # Execute at current market price immediately
    LIMIT = "LIMIT"             # Execute at specific limited price when reached
    PENDING = "PENDING"         # Place pending order at entry zone boundaries
    INVALID = "INVALID"         # Signal invalid for current market conditions


@dataclass
class EntryZoneResult:
    """Result of entry zone validation"""
    is_valid: bool                          # Signal is valid for trading
    order_type: OrderType                   # How to execute (MARKET, LIMIT, PENDING)
    entry_price: float                      # Actual price to use
    current_price: float                   # Current market price
    price_status: str                       # "IN_ZONE", "ABOVE_ZONE", "BELOW_ZONE"
    message: str                            # Human-readable explanation
    reason: str                             # Detailed reason
    
    def __str__(self):
        """Single-line summary for console logs (see print_entry_zone_analysis for full detail)."""
        status_icon = "✅" if self.is_valid else "❌"
        return (
            f"{status_icon} {self.order_type.value} @ {self.entry_price} | "
            f"mkt {self.current_price} | {self.price_status} | {self.message}"
        )


def validate_entry_zone(signal: Dict[str, Any]) -> EntryZoneResult:
    """
    Validate entry zone and determine execution strategy
    
    Compares current market price with entry zone to decide:
    - MARKET: Price is already in zone → execute immediately
    - LIMIT: Price hasn't reached zone → place limit order
    - PENDING: Price passed zone → validate or alert
    
    Args:
        signal (dict): Parsed signal with entry_min, entry_max, action, symbol
        
    Returns:
        EntryZoneResult: Validation result with execution strategy
    """
    try:
        # Extract signal components
        raw_symbol = str(signal.get("symbol") or "").strip()
        symbol = resolve_broker_symbol(raw_symbol) or raw_symbol
        action = signal.get("action")
        entry_min = signal.get("entry_min")
        entry_max = signal.get("entry_max")
        sl = signal.get("sl")
        
        if not symbol or not action or entry_min is None or entry_max is None:
            return EntryZoneResult(
                is_valid=False,
                order_type=OrderType.INVALID,
                entry_price=0,
                current_price=0,
                price_status="INVALID",
                message="Missing required fields in signal",
                reason="Signal missing entry zone or action"
            )
        
        # ============================================
        # GET CURRENT MARKET PRICE
        # ============================================
        if not mt5.symbol_select(symbol, True):
            return EntryZoneResult(
                is_valid=False,
                order_type=OrderType.INVALID,
                entry_price=0,
                current_price=0,
                price_status="SYMBOL_ERROR",
                message=f"Symbol {symbol} not available in MT5",
                reason=f"Symbol selection failed for {symbol}"
            )
        
        current_price, price_source, tick, symbol_info = _current_price_with_retry(action, symbol)
        if current_price is None:
            return EntryZoneResult(
                is_valid=False,
                order_type=OrderType.INVALID,
                entry_price=0,
                current_price=0,
                price_status="TICK_ERROR",
                message="Could not get current price from MT5",
                reason=f"MT5 tick data unavailable or zero-priced for {symbol}"
            )
        if tick is None:
            print(f"Warning: MT5 tick unavailable for {symbol}; using {price_source}={current_price}")
        elif price_source not in {"tick.ask", "tick.bid"}:
            print(f"Warning: MT5 {price_source} used for {symbol}; primary tick side was unavailable/zero")

        check_min = signal.get("entry_check_min")
        check_max = signal.get("entry_check_max")
        if check_min is not None and check_max is not None:
            zone_min = float(check_min)
            zone_max = float(check_max)
            exact_entry = round(float(signal.get("entry") or entry_min), 5)
            if zone_min <= current_price <= zone_max:
                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.MARKET,
                    entry_price=current_price,
                    current_price=current_price,
                    price_status="IN_ZONE",
                    message="Price in Eliz alert check zone — execute at market",
                    reason=(
                        f"Market {current_price} within check zone "
                        f"[{zone_min}, {zone_max}]"
                    ),
                )
            if action == "BUY":
                if current_price > zone_max:
                    return EntryZoneResult(
                        is_valid=True,
                        order_type=OrderType.LIMIT,
                        entry_price=exact_entry,
                        current_price=current_price,
                        price_status="ABOVE_ZONE",
                        message=(
                            f"Price above check zone — BUY LIMIT at exact entry {exact_entry}"
                        ),
                        reason=(
                            f"Market {current_price} > check zone {zone_max}; "
                            f"waiting for pullback to {exact_entry}"
                        ),
                    )
                return EntryZoneResult(
                    is_valid=False,
                    order_type=OrderType.INVALID,
                    entry_price=exact_entry,
                    current_price=current_price,
                    price_status="BELOW_ZONE",
                    message="Entry is out of our zone",
                    reason=(
                        f"Market {current_price} already below Eliz alert check zone "
                        f"[{zone_min}, {zone_max}]"
                    ),
                )
            if action == "SELL":
                if current_price < zone_min:
                    return EntryZoneResult(
                        is_valid=True,
                        order_type=OrderType.LIMIT,
                        entry_price=exact_entry,
                        current_price=current_price,
                        price_status="BELOW_ZONE",
                        message=(
                            f"Price below check zone — SELL LIMIT at exact entry {exact_entry}"
                        ),
                        reason=(
                            f"Market {current_price} < check zone {zone_min}; "
                            f"waiting for pullback to {exact_entry}"
                        ),
                    )
                return EntryZoneResult(
                    is_valid=False,
                    order_type=OrderType.INVALID,
                    entry_price=exact_entry,
                    current_price=current_price,
                    price_status="ABOVE_ZONE",
                    message="Entry is out of our zone",
                    reason=(
                        f"Market {current_price} already above Eliz alert check zone "
                        f"[{zone_min}, {zone_max}]"
                    ),
                )

        # Trade With Pat (and others) may label "Market" / "Limit" in text; execution type is
        # still chosen from price vs entry/zone below. MT5 maps pending to LIMIT vs STOP in trader.

        # ============================================
        # ANALYZE PRICE POSITION VS ENTRY ZONE
        # ============================================

        # Exact-entry signals use the range between entry and SL as the
        # immediate-execution window. This preserves the posted entry for
        # pending orders, while still allowing a direct fill when the market
        # has already moved partway toward the stop but has not invalidated the
        # setup yet.
        try:
            exact_entry = float(entry_min)
            exact_entry_mode = (
                entry_min is not None
                and entry_max is not None
                and abs(float(entry_max) - exact_entry) <= 1e-12
                and sl is not None
                and signal.get("entry_check_min") is None
                and signal.get("entry_check_max") is None
            )
        except (TypeError, ValueError):
            exact_entry = 0.0
            exact_entry_mode = False

        if exact_entry_mode:
            try:
                sl = float(sl)
            except (TypeError, ValueError):
                sl = None
                exact_entry_mode = False

        if exact_entry_mode and action == "BUY" and sl is not None and sl < exact_entry:
            bid_price, ask_price = _tick_bid_ask(tick, symbol_info)
            ask_for_checks = ask_price if ask_price is not None else current_price

            # Spread can straddle the posted entry (bid at/under entry, ask above it).
            # Treat that as an immediate fill instead of a pending limit that may never trigger.
            if (
                ask_for_checks > exact_entry
                and bid_price is not None
                and sl < bid_price <= exact_entry
            ):
                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.MARKET,
                    entry_price=ask_for_checks,
                    current_price=ask_for_checks,
                    price_status="AT_ENTRY",
                    message="Bid at/under exact buy entry with ask above — execute at market",
                    reason=(
                        f"Bid {bid_price} <= entry {exact_entry} < ask {ask_for_checks}; "
                        "spread crosses posted entry"
                    ),
                )

            if ask_for_checks > exact_entry:
                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.LIMIT,
                    entry_price=exact_entry,
                    current_price=ask_for_checks,
                    price_status="ABOVE_ENTRY",
                    message="Price above exact buy entry - Place BUY LIMIT at posted entry",
                    reason=(
                        f"Market {ask_for_checks} > exact entry {exact_entry}; "
                        "waiting for pullback to the posted entry"
                    ),
                )

            if sl < ask_for_checks <= exact_entry:
                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.MARKET,
                    entry_price=ask_for_checks,
                    current_price=ask_for_checks,
                    price_status="BETWEEN_ENTRY_AND_SL",
                    message="Price is between exact buy entry and SL - Execute immediately at market",
                    reason=(
                        f"Market {ask_for_checks} is inside the live buy window "
                        f"({sl}, {exact_entry}]"
                    ),
                )

            return EntryZoneResult(
                is_valid=False,
                order_type=OrderType.INVALID,
                entry_price=ask_for_checks,
                current_price=ask_for_checks,
                price_status="AT_OR_BELOW_SL",
                message="Price is already at or below the buy stop loss",
                reason=f"Market {ask_for_checks} <= SL {sl}; buy setup is no longer valid",
            )

        if exact_entry_mode and action == "SELL" and sl is not None and sl > exact_entry:
            bid_price, ask_price = _tick_bid_ask(tick, symbol_info)
            bid_for_checks = bid_price if bid_price is not None else current_price

            if (
                bid_for_checks < exact_entry
                and ask_price is not None
                and exact_entry <= ask_price < sl
            ):
                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.MARKET,
                    entry_price=bid_for_checks,
                    current_price=bid_for_checks,
                    price_status="AT_ENTRY",
                    message="Ask at/above exact sell entry with bid below — execute at market",
                    reason=(
                        f"Bid {bid_for_checks} < entry {exact_entry} <= ask {ask_price}; "
                        "spread crosses posted entry"
                    ),
                )

            if bid_for_checks < exact_entry:
                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.LIMIT,
                    entry_price=exact_entry,
                    current_price=bid_for_checks,
                    price_status="BELOW_ENTRY",
                    message="Price below exact sell entry - Place SELL LIMIT at posted entry",
                    reason=(
                        f"Market {bid_for_checks} < exact entry {exact_entry}; "
                        "waiting for price to return to the posted entry"
                    ),
                )

            if exact_entry <= bid_for_checks < sl:
                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.MARKET,
                    entry_price=bid_for_checks,
                    current_price=bid_for_checks,
                    price_status="BETWEEN_ENTRY_AND_SL",
                    message="Price is between exact sell entry and SL - Execute immediately at market",
                    reason=(
                        f"Market {bid_for_checks} is inside the live sell window "
                        f"[{exact_entry}, {sl})"
                    ),
                )

            return EntryZoneResult(
                is_valid=False,
                order_type=OrderType.INVALID,
                entry_price=bid_for_checks,
                current_price=bid_for_checks,
                price_status="AT_OR_ABOVE_SL",
                message="Price is already at or above the sell stop loss",
                reason=f"Market {bid_for_checks} >= SL {sl}; sell setup is no longer valid",
            )

        # For BUY orders
        if action == "BUY":
            # BUY entry zone: entry_min (start) to entry_max (end)
            if current_price > entry_max:
                # Above zone: we wait for pullback (limit/stop at zone), not market chase.
                # TPs must still make sense vs the *zone* (above entry_max), not vs spike price.
                tps = signal.get("tp") or []
                if tps and all(float(tp) <= float(entry_max) for tp in tps):
                    return EntryZoneResult(
                        is_valid=False,
                        order_type=OrderType.INVALID,
                        entry_price=current_price,
                        current_price=current_price,
                        price_status="ABOVE_ZONE",
                        message="TP levels are not above the buy zone ceiling",
                        reason=(
                            f"All TPs must be above entry_max {entry_max} for this setup; "
                            f"got {tps}"
                        ),
                    )

                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.LIMIT,
                    entry_price=entry_max,
                    current_price=current_price,
                    price_status="ABOVE_ZONE",
                    message=(
                        "Price above buy zone — BUY LIMIT at top of zone "
                        "(wait for pullback; no market chase)"
                    ),
                    reason=(
                        f"Market {current_price} > entry_max {entry_max}; "
                        f"limit entry at {entry_max}"
                    ),
                )
            
            elif entry_min <= current_price <= entry_max:
                # Price is IN entry zone - ready to execute
                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.MARKET,
                    entry_price=current_price,
                    current_price=current_price,
                    price_status="IN_ZONE",
                    message="✅ Price in entry zone - Execute immediately at market",
                    reason=f"Market price {current_price} within zone [{entry_min}, {entry_max}]"
                )
            
            else:  # current_price < entry_min
                # Price is BELOW entry zone - not reached yet, place limit order
                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.LIMIT,
                    entry_price=entry_min,
                    current_price=current_price,
                    price_status="BELOW_ZONE",
                    message="Price below entry zone - Place limit order at lowest zone",
                    reason=f"Market price {current_price} < entry_min {entry_min}, will wait for pullback"
                )
        
        # For SELL orders
        else:  # action == "SELL"
            # Zone is above current → wait for price to rise (SELL LIMIT at entry_min).
            # Zone is below current → wait for pullback down (SELL STOP at entry_max); LIMIT would be invalid (below bid).
            if current_price < entry_min:
                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.LIMIT,
                    entry_price=entry_min,
                    current_price=current_price,
                    price_status="BELOW_ZONE",
                    message="Price below sell zone - Place SELL LIMIT at lower zone edge",
                    reason=(
                        f"Market {current_price} < entry_min {entry_min}; "
                        "waiting for price to reach zone"
                    ),
                )

            elif entry_min <= current_price <= entry_max:
                # Price is IN entry zone - ready to execute
                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.MARKET,
                    entry_price=current_price,
                    current_price=current_price,
                    price_status="IN_ZONE",
                    message="✅ Price in entry zone - Execute immediately at market",
                    reason=f"Market price {current_price} within zone [{entry_min}, {entry_max}]"
                )

            else:  # current_price > entry_max
                return EntryZoneResult(
                    is_valid=True,
                    order_type=OrderType.PENDING,
                    entry_price=entry_max,
                    current_price=current_price,
                    price_status="ABOVE_ZONE",
                    message="Price above sell zone - Place SELL STOP at upper zone edge",
                    reason=(
                        f"Market {current_price} > entry_max {entry_max}; "
                        "SELL STOP when price pulls back to zone"
                    ),
                )
    
    except Exception as e:
        return EntryZoneResult(
            is_valid=False,
            order_type=OrderType.INVALID,
            entry_price=0,
            current_price=0,
            price_status="ERROR",
            message=f"Error validating entry zone: {e}",
            reason=str(e)
        )


