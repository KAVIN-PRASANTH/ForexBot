"""Risk management module for trading signal validation and lot sizing"""
from .validator import validate_signal, ValidationResult
from .lot_calculator import (
    calculate_risk_based_lot,
    calculate_default_lot,
    estimate_actual_risk,
    resolve_trade_lot,
)
from .risk_rules import RiskParameters, get_risk_parameters
from .entry_validator import (
    validate_entry_zone,
    OrderType,
    EntryZoneResult,
)

__all__ = [
    "validate_signal",
    "ValidationResult",
    "calculate_risk_based_lot",
    "calculate_default_lot",
    "estimate_actual_risk",
    "resolve_trade_lot",
    "RiskParameters",
    "get_risk_parameters",
    "validate_entry_zone",
    "OrderType",
    "EntryZoneResult",
]
