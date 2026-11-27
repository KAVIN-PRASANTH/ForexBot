from src.parsers.top_trading_signals import parse_signal, _normalize_text, _SYMBOL_PATTERN

message = """**📉AUD-NZD Free Signal!** ** **⭕️**Sell**! **— ****#AUDNZD**** **strong bearish displacement broke below a supply zone, confirming distribution and downside intent. Price remains under the imbalance, with liquidity resting lower and favoring continued weakness. **------------------ 🟢Stop Loss: 1.2148 🟢Take Profit: 1.2103 🟢Entry: 1.2128 🟢Time Frame: 3H** **----------------—** **Sell!🔽 —**"""

result = parse_signal(message)
if result:
    print('✅ PARSED!')
    print(f'Symbol: {result["symbol"]}')
    print(f'Action: {result["action"]}')
    print(f'Entry: {result["entry"]}')
    print(f'SL: {result["sl"]}')
    print(f'TP: {result["tp"]}')
else:
    print('❌ Parse failed')
    norm = _normalize_text(message)
    print(f'Normalized (first 150 chars): {norm[:150]}...')
    
    from src.parsers.top_trading_signals import (
        _ACTION_SEARCH, _ENTRY_PATTERN, _SL_PATTERN, _TP_PATTERN
    )
    print(f'\nPattern match results:')
    print(f'  Symbol: {bool(_SYMBOL_PATTERN.search(norm))}')
    print(f'  Action: {bool(_ACTION_SEARCH.search(norm))}')
    print(f'  Entry: {bool(_ENTRY_PATTERN.search(norm))}')
    print(f'  SL: {bool(_SL_PATTERN.search(norm))}')
    print(f'  TP: {bool(_TP_PATTERN.search(norm))}')
