# FX Trading Bot - Production Grade

Automated trading bot that receives trading signals from Telegram channels and executes trades on MetaTrader5 (MT5) platform.

## 📁 Project Architecture

```
FX_Trading_Bot/
├── src/                          # Application source code
│   ├── __init__.py
│   ├── config/                   # Configuration management
│   │   ├── __init__.py
│   │   └── settings.py          # Environment variables & global settings
│   │
│   ├── meta/                     # MetaTrader5 trading operations
│   │   ├── __init__.py
│   │   └── trader.py            # MT5 connection, order placement, position management
│   │
│   ├── parsers/                  # Trading signal parsers per channel
│   │   ├── __init__.py
│   │   ├── channel_manager.py   # Channel-to-parser mapping & management
│   │   ├── gtmofx.py            # GTMOFX channel parser
│   │   ├── tradewithpatfree.py  # Trade With Pat Free channel parser
│   │   └── bengoldtrader.py     # Ben Gold Trader channel parser
│   │
│   └── telegram/                 # Telegram bot & signal reception
│       ├── __init__.py
│       └── client.py            # Telegram client, signal handler
│
├── main.py                       # Application entry point
├── requirements.txt              # Python dependencies
├── .env                          # Environment variables (not in git)
├── .gitignore                    # Git ignore rules
└── README.md                     # Documentation
```

## 🚀 Quick Start

### 1. Setup Environment

```bash
# Clone/download project
cd FX_Trading_Bot

# Create virtual environment
python -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt
```

### 2. Configure Environment

Create `.env` file in project root:

```env
# Telegram Configuration
API_ID=your_telegram_api_id
API_HASH=your_telegram_api_hash

# Trading Configuration
CHANNEL=your_primary_channel
LOT_SIZE=0.01

# Debug Mode (optional)
DEBUG=False
LOG_LEVEL=INFO
```

### 3. Run Application

```bash
python main.py
```

## 📊 Supported Channels

1. **GTMOFX** - Gold trading signals
2. **Trade With Pat Free** - Forex pair signals
3. **Ben Gold Trader** - Gold trading signals
4. **Collective Signals 9626** - Mixed signals (uses Ben parser)

## 🔄 Signal Flow

```
Telegram Channel Message
         ↓
   Signal Handler (telegram/client.py)
         ↓
   Channel Parser (parsers/*.py)
         ↓
   Risk-Based Lot Calculation
         ↓
 MT5 Order Placement (meta/trader.py)
         ↓
   TP1 Monitoring & Breakeven Move
```

## 🛠️ Development

### Adding a New Channel Parser

1. Create new parser in `src/parsers/new_channel.py`:

```python
def parse_signal(message):
    """Parse signal from new channel"""
    # Extract: action, symbol, entry, sl, tp
    return {
        "action": "BUY" or "SELL",
        "symbol": "XAUUSD",
        "entry": 4500.5,
        "sl": 4495.0,
        "tp": [4510.0, 4520.0, 4530.0]
    }
```

2. Register in `src/parsers/channel_manager.py`:

```python
from .new_channel import parse_signal as parse_new_channel

CHANNEL_PARSER_MAP = {
    # ... existing channels ...
    "new_channel_name": {
        "parser": parse_new_channel,
        "risk_based": True,
    },
}
```

### Code Structure Principles

- **Modularity**: Each component has a single responsibility
- **Configuration**: All settings in `config/` module
- **Parsers**: Channel-specific logic isolated in separate modules
- **Error Handling**: Graceful error recovery with logging
- **Documentation**: Clear docstrings and type hints

## 📋 Features

✅ Multiple channel support with dedicated parsers  
✅ Risk-based lot sizing (1% account risk)  
✅ Automatic TP1 monitoring with breakeven SL move  
✅ Duplicate signal prevention  
✅ Async Telegram signal reception  
✅ Thread-safe MT5 order placement  
✅ Production-grade modular architecture  

## ⚠️ Important Notes

- **Live Trading**: This bot places LIVE trades on MT5. Use with caution.
- **Testing**: Test with small lot sizes first
- **Monitoring**: Monitor logs and MT5 terminal during operation
- **Backup**: Keep backups of configurations and session files

## 🔐 Security

- Never commit `.env` file with real credentials
- Use environment variables for sensitive data
- Restrict file permissions on `.env`
- Validate all signal formats before trading

## 📚 Dependencies

- `MetaTrader5`: MT5 platform trading API
- `telethon`: Telegram client library
- `python-dotenv`: Environment variable management
- `asyncio`: Asynchronous I/O

## 📞 Support

For issues or questions, check:
1. MT5 terminal logs
2. Application console output
3. Signal format from each channel
4. Network connectivity to Telegram/MT5

---

**Version**: 1.0.0  
**Status**: Production Ready
