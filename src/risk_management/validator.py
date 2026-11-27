"""
Signal validation module
Validates trading signals for required fields and logical consistency
"""
from dataclasses import dataclass
from typing import Optional, Dict, Any

_MAX_ENTRY_SL_DIFF = 10.0


@dataclass
class ValidationResult:
    """Result of signal validation"""
    is_valid: bool
    errors: list
    warnings: list
    
    def __str__(self):
        status = "✅ VALID" if self.is_valid else "❌ INVALID"
        msg = f"{status}\n"
        if self.errors:
            msg += f"Errors: {', '.join(self.errors)}\n"
        if self.warnings:
            msg += f"Warnings: {', '.join(self.warnings)}\n"
        return msg


def validate_signal(signal: Optional[Dict[str, Any]]) -> ValidationResult:
    """
    Comprehensive signal validation
    Checks required fields, data types, and logical consistency
    
    Args:
        signal (dict): Parsed trading signal to validate
        
    Returns:
        ValidationResult: Validation result with errors and warnings
        
    Required fields:
        - action: "BUY" or "SELL"
        - symbol: Trading symbol (e.g., "XAUUSD")
        - entry_min: Minimum entry price (float)
        - entry_max: Maximum entry price (float)
        - sl: Stop loss price (float)
        - tp: List of take profit levels (list of floats)
    """
    errors = []
    warnings = []
    
    # Check if signal exists
    if signal is None:
        errors.append("Signal is None")
        return ValidationResult(False, errors, warnings)
    
    if not isinstance(signal, dict):
        errors.append("Signal must be a dictionary")
        return ValidationResult(False, errors, warnings)
    
    # ============================================
    # REQUIRED FIELDS VALIDATION
    # ============================================
    
    # Validate ACTION
    action = signal.get("action")
    if not action:
        errors.append("Missing 'action' field")
    elif action not in ["BUY", "SELL"]:
        errors.append(f"Invalid action '{action}' - must be 'BUY' or 'SELL'")
    
    # Validate SYMBOL
    symbol = signal.get("symbol")
    if not symbol:
        errors.append("Missing 'symbol' field")
    elif not isinstance(symbol, str) or len(symbol) < 2:
        errors.append(f"Invalid symbol '{symbol}' - must be non-empty string")
    
    # Validate ENTRY ZONE (entry_min and entry_max)
    entry_min = signal.get("entry_min")
    entry_max = signal.get("entry_max")
    entry = signal.get("entry")  # Backward compatibility
    
    # Check for entry zone
    if entry_min is None or entry_max is None:
        # Fallback to single entry point
        if entry is None:
            errors.append("Missing 'entry_min'/'entry_max' fields (or 'entry' for backward compatibility)")
        elif not isinstance(entry, (int, float)):
            errors.append(f"Invalid entry '{entry}' - must be numeric")
        elif entry <= 0:
            errors.append(f"Invalid entry '{entry}' - must be positive")
    else:
        # Validate entry zone
        if not isinstance(entry_min, (int, float)):
            errors.append(f"Invalid entry_min '{entry_min}' - must be numeric")
        elif entry_min <= 0:
            errors.append(f"Invalid entry_min '{entry_min}' - must be positive")
        
        if not isinstance(entry_max, (int, float)):
            errors.append(f"Invalid entry_max '{entry_max}' - must be numeric")
        elif entry_max <= 0:
            errors.append(f"Invalid entry_max '{entry_max}' - must be positive")
        
        # Check entry zone logic
        if entry_min is not None and entry_max is not None:
            if entry_min > entry_max:
                errors.append(f"Invalid entry zone: entry_min ({entry_min}) > entry_max ({entry_max})")
            elif entry_min == entry_max:
                warnings.append("Entry zone has no range (single price)")
    
    # Validate SL (Stop Loss)
    sl = signal.get("sl")
    if sl is None:
        errors.append("Missing 'sl' field")
    elif not isinstance(sl, (int, float)):
        errors.append(f"Invalid sl '{sl}' - must be numeric")
    elif sl <= 0:
        errors.append(f"Invalid sl '{sl}' - must be positive")
    
    # Validate TP (Take Profit)
    tp = signal.get("tp")
    if tp is None:
        errors.append("Missing 'tp' field")
    elif not isinstance(tp, (list, tuple)):
        errors.append(f"Invalid tp '{tp}' - must be list or tuple")
    elif len(tp) == 0:
        errors.append("TP list is empty - must have at least one target")
    else:
        # Validate each TP level
        for i, tp_level in enumerate(tp):
            if not isinstance(tp_level, (int, float)):
                errors.append(f"Invalid tp[{i}] '{tp_level}' - must be numeric")
            elif tp_level <= 0:
                errors.append(f"Invalid tp[{i}] '{tp_level}' - must be positive")
    
    # ============================================
    # LOGICAL CONSISTENCY VALIDATION
    # ============================================

    effective_entry = entry_max if entry_max is not None else entry
    has_zone = (
        entry_min is not None
        and entry_max is not None
        and isinstance(entry_min, (int, float))
        and isinstance(entry_max, (int, float))
        and entry_min < entry_max
    )

    if len(errors) == 0 and sl is not None:
        # BUY: SL below entry, TP above. SELL: SL above, TP below.
        # With an entry zone, compare SL/TP to the far side of the zone (all sources).
        if has_zone:
            if action == "BUY":
                if sl >= entry_min:
                    errors.append(
                        f"BUY signal: SL ({sl}) must be below entry zone "
                        f"floor ({entry_min})"
                    )
            else:
                if sl <= entry_max:
                    errors.append(
                        f"SELL signal: SL ({sl}) must be above entry zone "
                        f"ceiling ({entry_max})"
                    )

            if isinstance(tp, (list, tuple)):
                for i, tp_level in enumerate(tp):
                    if action == "BUY":
                        if tp_level <= entry_max:
                            errors.append(
                                f"BUY signal: TP[{i}] ({tp_level}) must be above entry zone "
                                f"ceiling ({entry_max})"
                            )
                    else:
                        if tp_level >= entry_min:
                            errors.append(
                                f"SELL signal: TP[{i}] ({tp_level}) must be below entry zone "
                                f"floor ({entry_min})"
                            )
        elif effective_entry is not None:
            if action == "BUY":
                if sl >= effective_entry:
                    errors.append(
                        f"BUY signal: SL ({sl}) must be below entry ({effective_entry})"
                    )
            else:
                if sl <= effective_entry:
                    errors.append(
                        f"SELL signal: SL ({sl}) must be above entry ({effective_entry})"
                    )

            if isinstance(tp, (list, tuple)):
                for i, tp_level in enumerate(tp):
                    if action == "BUY":
                        if tp_level <= effective_entry:
                            errors.append(
                                f"BUY signal: TP[{i}] ({tp_level}) must be above entry "
                                f"({effective_entry})"
                            )
                    else:
                        if tp_level >= effective_entry:
                            errors.append(
                                f"SELL signal: TP[{i}] ({tp_level}) must be below entry "
                                f"({effective_entry})"
                            )

            entry_sl_diff = abs(float(effective_entry) - float(sl))
            if entry_sl_diff > _MAX_ENTRY_SL_DIFF:
                errors.append(
                    f"Entry/SL distance too wide: {entry_sl_diff:.2f} > {_MAX_ENTRY_SL_DIFF:.2f} "
                    "(likely typo in SL or entry)"
                )
    
    # ============================================
    # WARNINGS
    # ============================================
    
    if (
        entry_min is not None
        and entry_max is not None
        and sl is not None
        and effective_entry is not None
    ):
        # Calculate pips from entry_min to SL
        pips = abs(effective_entry - sl)
        if pips < 0.01:
            warnings.append(f"Very tight SL: Only {pips} pips from entry")
        elif pips > 1000:
            warnings.append(f"Very wide SL: {pips} pips from entry (check values)")
    
    if isinstance(tp, (list, tuple)) and entry_max is not None:
        # Check for unrealistic TP values
        if len(tp) > 0:
            max_tp = max(tp)
            profit_range = abs(max_tp - entry_max)
            if profit_range < 0.01:
                warnings.append("Very tight TP levels - may not be achievable")
    
    # Lot size check (optional field)
    lot_size = signal.get("lot_size")
    if lot_size is not None:
        if not isinstance(lot_size, (int, float)):
            errors.append(f"Invalid lot_size '{lot_size}' - must be numeric")
        elif lot_size <= 0:
            errors.append(f"Invalid lot_size '{lot_size}' - must be positive")
        elif lot_size > 100:
            warnings.append(f"Unusually large lot size: {lot_size}")
    
    is_valid = len(errors) == 0
    
    return ValidationResult(is_valid, errors, warnings)
