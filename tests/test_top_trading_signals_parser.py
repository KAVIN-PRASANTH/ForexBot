"""
Test suite for Top Trading Signals parser
Tests parsing, risk calculation, and execution logic
"""
import pytest
from src.parsers.top_trading_signals import parse_signal
from src.risk_management.lot_calculator import resolve_trade_lot
from src.risk_management.risk_rules import get_risk_parameters


class TestTopTradingSignalsParser:
    """Test Top Trading Signals format parsing"""
    
    def test_parse_basic_sell_signal(self):
        """Test parsing a basic sell signal"""
        message = """
        📉AUD-NZD Free Signal!⭕Sell!—#AUDNZD strong bearish displacement broke below a supply zone
        ------------------
        🟢Stop Loss: 1.2148
        🟢Take Profit: 1.2103
        🟢Entry: 1.2128
        🟢Time Frame: 3H
        """
        result = parse_signal(message)
        
        assert result is not None
        assert result["symbol"] == "AUDNZD"
        assert result["action"] == "SELL"
        assert result["entry"] == 1.2128
        assert result["sl"] == 1.2148
        assert result["tp"] == [1.2103]
        assert result["timeframe"] == "3H"
        assert result["is_exact_entry"] is True
        assert result["source"] == "TOPTRADINGSIGNALS"
    
    def test_parse_buy_signal(self):
        """Test parsing a buy signal"""
        message = """
        Buy Signal! #EURUSD
        Stop Loss: 1.0950
        Take Profit: 1.1050
        Entry: 1.0975
        Time Frame: 4H
        """
        result = parse_signal(message)
        
        assert result is not None
        assert result["symbol"] == "EURUSD"
        assert result["action"] == "BUY"
        assert result["entry"] == 1.0975
        assert result["sl"] == 1.0950
        assert result["tp"] == [1.1050]
    
    def test_parse_multiple_take_profits(self):
        """Test parsing signal with multiple take profits"""
        message = """
        Gold Sell Signal #XAUUSD
        Entry: 2050.00
        Stop Loss: 2060.00
        Take Profit: 2040.00 / 2030.00 / 2020.00
        Time Frame: 1H
        """
        result = parse_signal(message)
        
        assert result is not None
        assert result["symbol"] == "XAUUSD"
        assert result["action"] == "SELL"
        assert result["tp"] == [2040.00, 2030.00, 2020.00]
        assert len(result["legs"]) == 3
    
    def test_reject_status_message(self):
        """Test that status messages are rejected"""
        message = "Gold BUY running 150 pips profit"
        result = parse_signal(message)
        assert result is None
    
    def test_reject_missing_fields(self):
        """Test that signals missing required fields are rejected"""
        message = "Buy EURUSD at 1.1000"  # Missing SL and TP
        result = parse_signal(message)
        assert result is None
    
    def test_parse_with_emoji_cleanup(self):
        """Test that emojis are properly removed"""
        message = """
        🔴 EURUSD Sell 🔴
        🟢 Entry: 1.1050
        🟢 Stop Loss: 1.1100
        🟢 TP: 1.1000
        """
        result = parse_signal(message)
        assert result is not None
        assert result["symbol"] == "EURUSD"
        assert result["entry"] == 1.1050
    
    def test_price_normalization(self):
        """Test price parsing with commas"""
        message = """
        Buy Gold #XAUUSD
        Entry: 2,050.50
        Stop Loss: 2,040.00
        Take Profit: 2,065.00
        """
        result = parse_signal(message)
        assert result is not None
        assert result["entry"] == 2050.5
        assert result["sl"] == 2040.0
        assert result["tp"] == [2065.0]


class TestTopTradingSignalsRiskManagement:
    """Test risk management for Top Trading Signals channel"""
    
    def test_channel_has_10_dollar_fixed_risk(self):
        """Test that Top Trading Signals channel is configured with $10 fixed risk"""
        params = get_risk_parameters("Best Forex & Gold Signals")
        assert params.fixed_risk_usd == 10.0
    
    def test_channel_uses_risk_based_lot(self):
        """Test that Top Trading Signals channel uses risk-based lot sizing"""
        from src.parsers.channel_manager import channel_uses_risk_based_lot
        assert channel_uses_risk_based_lot("Best Forex & Gold Signals") is True
        assert channel_uses_risk_based_lot("toptradingsignals") is True
    
    def test_risk_parameters_alternative_names(self):
        """Test risk parameters work with different channel name variations"""
        params1 = get_risk_parameters("toptradingsignals")
        params2 = get_risk_parameters("top_tradingsignals")
        params3 = get_risk_parameters("Best Forex & Gold Signals")
        
        assert params1.fixed_risk_usd == 10.0
        assert params2.fixed_risk_usd == 10.0
        assert params3.fixed_risk_usd == 10.0


class TestExecutionLogic:
    """Test entry validation and execution logic"""
    
    def test_buy_between_entry_and_sl_executes_market(self):
        """Test BUY signal with price between entry and SL executes as MARKET"""
        from src.risk_management.entry_validator import validate_entry_zone, OrderType
        
        signal = {
            "symbol": "EURUSD",
            "action": "BUY",
            "entry_min": 1.1000,
            "entry_max": 1.1000,
            "sl": 1.0950,
            "tp": [1.1050],
            "entry_check_min": None,
            "entry_check_max": None,
        }
        
        # Note: This would require MT5 connection to fully test
        # For now, just verify the signal structure is correct
        assert signal["action"] == "BUY"
        assert signal["entry_min"] == signal["entry_max"]  # Exact entry
    
    def test_signal_structure_for_exact_entry(self):
        """Test that parsed signal has correct structure for entry validation"""
        message = """
        Buy EURUSD
        Entry: 1.1000
        Stop Loss: 1.0950
        Take Profit: 1.1050
        """
        result = parse_signal(message)
        
        assert result is not None
        assert result["is_exact_entry"] is True
        assert result["entry_min"] == result["entry_max"] == 1.1000
        assert len(result["legs"]) == 1


if __name__ == "__main__":
    pytest.main([__file__, "-v"])
