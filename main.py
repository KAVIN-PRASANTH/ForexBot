"""
FX Trading Bot - Main Entry Point
Orchestrates MT5 initialization and Telegram signal reception

Production-Grade Architecture:
├── src/
│   ├── config/     -> Configuration management
│   ├── meta/       -> MetaTrader5 trading operations
│   ├── parsers/    -> Channel-specific signal parsers
│   └── telegram/   -> Telegram bot and clients
└── main.py         -> Application entry point
"""
import asyncio
import sys
import traceback
from src.telegram import start_bot
from src.meta import init_mt5


if sys.stdout.encoding and sys.stdout.encoding.lower().startswith("cp"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if sys.stderr.encoding and sys.stderr.encoding.lower().startswith("cp"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")


async def main():
    """
    Main application entry point
    Initializes MT5 connection and starts Telegram bot with error handling
    """
    print("=" * 50)
    print("FX TRADING BOT - STARTING")
    print("=" * 50)

    while True:
        print("\nStarting MetaTrader5...")
        if init_mt5():
            break
        print("MT5 unavailable. Retrying in 5 seconds...")
        await asyncio.sleep(5)

    print("\nStarting Telegram Bot...")

    while True:
        try:
            await start_bot()
        except asyncio.CancelledError:
            print("\nBot cancelled — shutting down.")
            break
        except KeyboardInterrupt:
            print("\nKeyboard interrupt — shutting down.")
            break
        except Exception:
            traceback.print_exc()
            print("Restarting in 5 seconds...")
            await asyncio.sleep(5)


if __name__ == "__main__":
    print("Starting FX Trading Bot Application...\n")
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("\nShutdown complete.")