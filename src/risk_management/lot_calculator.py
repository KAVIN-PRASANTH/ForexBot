"""
Lot size calculation module.

Lot sizing is strict:
- each leg targets the same fixed dollar risk
- the chosen lot is the largest valid broker lot that does not exceed that risk
- if even the minimum lot exceeds the target risk, the trade is rejected
"""
import math
from dataclasses import dataclass
from typing import Any, Dict, Optional

import MetaTrader5 as mt5

from src.mt5_symbols import resolve_broker_symbol


@dataclass
class LotCalculationResult:
    """Result of lot size calculation"""
    lot_size: float
    method: str
    risk_amount: Optional[float] = None
    pips: Optional[float] = None
    pip_value: Optional[float] = None
    actual_risk: Optional[float] = None
    can_place: bool = True
    reject_reason: Optional[str] = None
    min_lot: Optional[float] = None
    lot_step: Optional[float] = None

    def __str__(self):
        msg = f"Lot Size: {self.lot_size} ({self.method})\n"
        if self.risk_amount:
            msg += f"Risk Amount: ${self.risk_amount:.2f}\n"
        if self.pips:
            msg += f"Pips to SL: {self.pips}\n"
        if self.pip_value:
            msg += f"Pip Value: ${self.pip_value}\n"
        if self.actual_risk:
            msg += f"Actual Risk: ${self.actual_risk:.2f}\n"
        if self.reject_reason:
            msg += f"Reject Reason: {self.reject_reason}\n"
        return msg


def _effective_entry_from_signal(signal: Dict[str, Any]):
    entry_max = signal.get("entry_max")
    entry = signal.get("entry")  # Fallback to single entry
    execution_price = signal.get("execution_price")
    entry_price = signal.get("entry_price")
    return (
        execution_price
        if execution_price is not None
        else entry_price
        if entry_price is not None
        else entry_max
        if entry_max is not None
        else entry
    )


def _lot_digits(step: float) -> int:
    text = f"{float(step or 0):.8f}".rstrip("0")
    if "." not in text:
        return 0
    return len(text.split(".", 1)[1])


def _floor_lot_to_step(value: float, min_lot: float, step: float, max_lot: float) -> float:
    if value <= 0 or max_lot <= 0:
        return 0.0
    step = float(step or 0.01)
    if step <= 0:
        step = 0.01
    min_lot = float(min_lot or step)
    max_lot = float(max_lot or value)
    value = min(float(value), max_lot)
    digits = _lot_digits(step)
    steps = math.floor((value / step) + 1e-9)
    lot = round(steps * step, digits)
    if lot + 1e-9 < min_lot:
        return 0.0
    return round(min(max(lot, min_lot), max_lot), digits)


def _mt5_order_type_for_signal(signal: Dict[str, Any]) -> Optional[int]:
    action = str(signal.get("action") or "").strip().upper()
    if action == "BUY":
        return mt5.ORDER_TYPE_BUY
    if action == "SELL":
        return mt5.ORDER_TYPE_SELL
    return None


def _risk_via_mt5_profit(
    signal: Dict[str, Any],
    symbol: str,
    volume: float,
    entry_price: float,
    sl_price: float,
) -> Optional[float]:
    order_type = _mt5_order_type_for_signal(signal)
    if order_type is None:
        return None
    try:
        profit = mt5.order_calc_profit(
            order_type,
            symbol,
            float(volume),
            float(entry_price),
            float(sl_price),
        )
    except Exception:
        return None
    if profit is None:
        return None
    return round(abs(float(profit)), 2)


def _risk_per_lot(
    signal: Dict[str, Any],
    symbol: str,
    symbol_info: Any,
    entry_price: float,
    sl_price: float,
) -> tuple[Optional[float], Optional[float], Optional[float]]:
    point = float(getattr(symbol_info, "point", 0) or 0)
    pips = abs(float(entry_price) - float(sl_price)) / point if point > 0 else 0.0
    if pips <= 0:
        return None, None, None

    risk_one_lot = _risk_via_mt5_profit(signal, symbol, 1.0, entry_price, sl_price)
    if risk_one_lot is not None and risk_one_lot > 0:
        pip_value = risk_one_lot / pips if pips > 0 else None
        return risk_one_lot, pips, pip_value

    tick_size = float(getattr(symbol_info, "trade_tick_size", 0) or 0)
    tick_value = float(getattr(symbol_info, "trade_tick_value", 0) or 0)
    if tick_size > 0 and tick_value > 0:
        risk_one_lot = abs(float(entry_price) - float(sl_price)) / tick_size * tick_value
        if risk_one_lot > 0:
            pip_value = risk_one_lot / pips if pips > 0 else None
            return round(risk_one_lot, 2), pips, pip_value

    return None, pips, None


def _reject_lot(
    reason: str,
    *,
    risk_amount: Optional[float] = None,
    pips: Optional[float] = None,
    pip_value: Optional[float] = None,
    actual_risk: Optional[float] = None,
    min_lot: Optional[float] = None,
    lot_step: Optional[float] = None,
) -> LotCalculationResult:
    return LotCalculationResult(
        lot_size=0.0,
        method="risk_rejected",
        risk_amount=risk_amount,
        pips=pips,
        pip_value=pip_value,
        actual_risk=actual_risk,
        can_place=False,
        reject_reason=reason,
        min_lot=min_lot,
        lot_step=lot_step,
    )


def _sl_for_risk_sizing(signal: Dict[str, Any]) -> float:
    """SL distance for lot sizing when a dedicated risk SL differs from the order SL."""
    sl_risk = signal.get("sl_risk")
    if sl_risk is not None and float(sl_risk) > 0:
        return float(sl_risk)
    return float(signal.get("sl") or 0)


def estimate_actual_risk(signal: Dict[str, Any], lot_size: float) -> Optional[float]:
    """Estimate actual dollar risk for a specific lot size and signal SL distance."""
    try:
        symbol = resolve_broker_symbol(signal.get("symbol", "XAUUSD"))
        effective_entry = _effective_entry_from_signal(signal)
        sl = _sl_for_risk_sizing(signal)
        lot = float(lot_size or 0)
        if effective_entry is None or effective_entry <= 0 or sl <= 0 or lot <= 0:
            return None
        if not mt5.symbol_select(symbol, True):
            return None
        symbol_info = mt5.symbol_info(symbol)
        if symbol_info is None:
            return None
        risk = _risk_via_mt5_profit(signal, symbol, lot, float(effective_entry), float(sl))
        if risk is not None:
            return risk
        risk_one_lot, _pips, _pip_value = _risk_per_lot(
            signal,
            symbol,
            symbol_info,
            float(effective_entry),
            float(sl),
        )
        if risk_one_lot is None:
            return None
        return round(risk_one_lot * lot, 2)
    except Exception:
        return None


def calculate_risk_based_lot(
    signal: Dict[str, Any],
    account_balance: Optional[float] = None,
    risk_usd: float = 50.0,
    min_lot: float = 0.01,
    max_lot: float = 100.0,
) -> LotCalculationResult:
    """Calculate the largest broker-valid lot that stays within the target risk."""
    try:
        risk_amount = max(0.01, float(risk_usd))

        if account_balance is None:
            account = mt5.account_info()
            if account is not None:
                account_balance = account.balance
            else:
                account_balance = 0.0
                print("⚠️ Could not get account info from MT5 (balance display only)")
        
        symbol = resolve_broker_symbol(signal.get("symbol", "XAUUSD"))
        sl = _sl_for_risk_sizing(signal)
        
        # Prefer the actual execution/validated entry when available so risk sizing
        # matches the order price MT5 will use.
        effective_entry = _effective_entry_from_signal(signal)
        
        # Validate entry and SL
        if effective_entry is None or effective_entry <= 0 or sl <= 0 or effective_entry == sl:
            print(f"⚠️ Invalid entry ({effective_entry}) or SL ({sl})")
            return _reject_lot(
                f"Invalid entry ({effective_entry}) or SL ({sl}) for risk sizing",
                risk_amount=risk_amount,
            )
        
        # Select symbol in MT5
        if not mt5.symbol_select(symbol, True):
            print(f"⚠️ Symbol {symbol} not available in MT5")
            return _reject_lot(
                f"Symbol {symbol} not available in MT5 for risk sizing",
                risk_amount=risk_amount,
            )
        
        # Get symbol info
        symbol_info = mt5.symbol_info(symbol)
        if symbol_info is None:
            print(f"⚠️ Could not get symbol info for {symbol}")
            return _reject_lot(
                f"Could not get symbol info for {symbol}",
                risk_amount=risk_amount,
            )
        
        risk_per_lot, pips, pip_value = _risk_per_lot(
            signal,
            symbol,
            symbol_info,
            float(effective_entry),
            float(sl),
        )
        if not pips or pips <= 0:
            print(f"⚠️ Invalid pips calculation: {pips}")
            return _reject_lot(
                f"Invalid SL distance for {symbol}",
                risk_amount=risk_amount,
                pips=pips,
            )

        if risk_per_lot is None or risk_per_lot <= 0 or not pip_value or pip_value <= 0:
            print(f"⚠️ Invalid MT5 risk value for {symbol}: risk_per_lot={risk_per_lot}, pip_value={pip_value}")
            return _reject_lot(
                f"Could not calculate MT5-native risk for {symbol}",
                risk_amount=risk_amount,
                pips=pips,
                pip_value=pip_value,
            )
        broker_min_lot = float(getattr(symbol_info, "volume_min", 0) or 0)
        broker_max_lot = float(getattr(symbol_info, "volume_max", 0) or 0)
        broker_step = float(getattr(symbol_info, "volume_step", 0) or 0)

        effective_min_lot = max(float(min_lot or 0.01), broker_min_lot or 0.0, 0.01)
        effective_step = max(broker_step or 0.01, 0.01)
        effective_min_lot = max(effective_min_lot, effective_step)

        effective_max_lot = float(max_lot or 0.0)
        if broker_max_lot > 0:
            effective_max_lot = (
                min(effective_max_lot, broker_max_lot)
                if effective_max_lot > 0
                else broker_max_lot
            )
        if effective_max_lot <= 0:
            effective_max_lot = broker_max_lot if broker_max_lot > 0 else 100.0
        if effective_max_lot < effective_min_lot:
            return _reject_lot(
                f"Broker lot bounds invalid for {symbol}: min {effective_min_lot} > max {effective_max_lot}",
                risk_amount=risk_amount,
                pips=pips,
                pip_value=pip_value,
                min_lot=effective_min_lot,
                lot_step=effective_step,
            )

        exact_lot = risk_amount / risk_per_lot
        lot_size = _floor_lot_to_step(
            exact_lot,
            effective_min_lot,
            effective_step,
            effective_max_lot,
        )
        min_lot_risk = estimate_actual_risk(signal, effective_min_lot)
        if min_lot_risk is None:
            min_lot_risk = round(risk_per_lot * effective_min_lot, 2)
        if lot_size <= 0:
            reason = (
                f"Minimum lot {effective_min_lot:.2f} risks ${min_lot_risk:.2f}, "
                f"above target ${risk_amount:.2f}"
            )
            print(f"⚠️ {reason}")
            return _reject_lot(
                reason,
                risk_amount=risk_amount,
                pips=pips,
                pip_value=pip_value,
                actual_risk=min_lot_risk,
                min_lot=effective_min_lot,
                lot_step=effective_step,
            )

        actual_risk = estimate_actual_risk(signal, lot_size)
        if actual_risk is None:
            actual_risk = round(risk_per_lot * lot_size, 2)
        while actual_risk > risk_amount + 0.01 and lot_size - effective_step >= effective_min_lot:
            lot_size = _floor_lot_to_step(
                lot_size - effective_step,
                effective_min_lot,
                effective_step,
                effective_max_lot,
            )
            actual_risk = estimate_actual_risk(signal, lot_size)
            if actual_risk is None:
                actual_risk = round(risk_per_lot * lot_size, 2)

        if actual_risk > risk_amount + 0.01:
            reason = (
                f"Minimum valid lot {lot_size:.2f} risks ${actual_risk:.2f}, "
                f"above target ${risk_amount:.2f}"
            )
            print(f"⚠️ {reason}")
            return _reject_lot(
                reason,
                risk_amount=risk_amount,
                pips=pips,
                pip_value=pip_value,
                actual_risk=actual_risk,
                min_lot=effective_min_lot,
                lot_step=effective_step,
            )
        
        print(
            f"Lot calc: bal ${account_balance:.2f} | target ${risk_amount:.2f} | "
            f"pips {pips:.2f} | pip ${pip_value:.5f} | exact {exact_lot:.4f} "
            f"-> {lot_size} lots | actual ${actual_risk:.2f}"
        )
        
        return LotCalculationResult(
            lot_size=lot_size,
            method="risk_based",
            risk_amount=risk_amount,
            pips=pips,
            pip_value=pip_value,
            actual_risk=actual_risk,
            can_place=True,
            min_lot=effective_min_lot,
            lot_step=effective_step,
        )
        
    except Exception as e:
        print(f"❌ Error calculating risk-based lot: {e}")
        return _reject_lot(
            f"Risk sizing error: {e}",
            risk_amount=float(risk_usd or 0),
        )


def calculate_default_lot(default_size: float = 0.01) -> LotCalculationResult:
    """
    Use default fixed lot size
    
    Args:
        default_size (float): Default lot size to use
        
    Returns:
        LotCalculationResult: Default lot size result
    """
    return LotCalculationResult(
        lot_size=round(max(0.01, default_size), 2),
        method="default"
    )


def resolve_trade_lot(
    signal: Dict[str, Any],
    channel_name: Optional[str] = None,
    risk_usd: Optional[float] = None,
) -> LotCalculationResult:
    """Risk-based lot when the channel opts in; otherwise fixed default lot."""
    from src.config.settings import FIXED_RISK_USD
    from src.parsers.channel_manager import channel_uses_risk_based_lot
    from src.risk_management.risk_rules import get_risk_parameters

    risk_params = get_risk_parameters(channel_name)
    if not channel_uses_risk_based_lot(channel_name):
        return calculate_default_lot(risk_params.default_lot_size)

    target = float(risk_usd if risk_usd is not None else FIXED_RISK_USD)
    return calculate_risk_based_lot(
        signal,
        risk_usd=target,
        min_lot=risk_params.min_lot_size,
        max_lot=risk_params.max_lot_size,
    )


