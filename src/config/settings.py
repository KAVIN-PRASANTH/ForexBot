"""
Application settings and configurations
Load environment variables and define global constants
"""
import os
import sys
from dotenv import load_dotenv

load_dotenv()

# ============================================
# TELEGRAM CONFIGURATION
# ============================================
_raw_api_id = os.getenv("API_ID")
if not _raw_api_id:
    print("FATAL: API_ID not set in .env — copy .env.example to .env and fill in your values.")
    sys.exit(1)
API_ID = int(_raw_api_id)

API_HASH = os.getenv("API_HASH")
if not API_HASH:
    print("FATAL: API_HASH not set in .env — copy .env.example to .env and fill in your values.")
    sys.exit(1)

# Live Eliz VIP channel (no @username).
ELIZFXACADEMY_TELEGRAM_PEER_ID = -1002340964636
# Test / collect channel — same Eliz signal format as VIP.
ELIZ_TEST_TELEGRAM_USERNAME = "collectivesignals9626"

# Top Trading Signals channel — real live signals (t.me/top_tradingsignals)
TOPTRADINGSIGNALS_CHANNEL_PEER_ID = -1001196272579

# My Billion public test/reference peer ID.
MYBILLIONFOREX_TELEGRAM_PEER_ID = -1001175415497

# VIP "MY BILLION FX PREMIUM™" (private channel; no @username)
_raw_mybillion_prem = os.getenv("MYBILLION_PREMIUM_PEER_ID", "-1001879135268")
try:
    MYBILLION_PREMIUM_PEER_ID = int(_raw_mybillion_prem)
except (ValueError, TypeError):
    MYBILLION_PREMIUM_PEER_ID = -1001879135268

# Tania Trading Academy ☀️ channel (t.me/TaniaTradingAcademyOfficial)
TANIA_TRADING_ACADEMY_PEER_ID = -1003770637764

# WOLF TRADING PREMIUM (VIP)™ channel
WOLF_TRADING_VIP_PEER_ID = -1003963885278

# Active Telegram channels (only Tania Trading and MyBillion enabled)
CHANNELS = [
    TANIA_TRADING_ACADEMY_PEER_ID,            # Tania Trading Academy ☀️
    MYBILLION_PREMIUM_PEER_ID,                # MY BILLION FX PREMIUM™
]



# ============================================
# TRADING CONFIGURATION
# ============================================
LOT_SIZE = float(os.getenv("LOT_SIZE", 0.01))
FIXED_RISK_USD = float(os.getenv("FIXED_RISK_USD", "70.0"))
ELIZ_ALERT_FIXED_LOT = float(os.getenv("ELIZ_ALERT_FIXED_LOT", "0.10"))

# ============================================
# TRADE ANALYTICS
# ============================================
TRADE_ANALYTICS_ENABLED = os.getenv("TRADE_ANALYTICS_ENABLED", "true").lower() in (
    "1",
    "true",
    "yes",
)

# Local append-only text log for signals that were not placed (under data/).
SIGNAL_NOTEBOOK_ENABLED = os.getenv("SIGNAL_NOTEBOOK_ENABLED", "true").lower() in (
    "1",
    "true",
    "yes",
)
SIGNAL_NOTEBOOK_REL_PATH = os.getenv("SIGNAL_NOTEBOOK_REL_PATH", "data/signal_notebook.txt")
