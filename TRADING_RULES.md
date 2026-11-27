# Trading Rules — My Billion Forex Bot

This document describes how the bot listens to Telegram, turns channel posts into trades on MetaTrader 5 (MT5), and manages stop loss (SL), take profit (TP), breakeven (BE), and pending orders.

It reflects the **current** codebase after channel cleanup: only **My Billion Forex** signal format on two feeds.

---

## 1. Supported channels

| Channel | How it is matched |
|---------|-------------------|
| **collectivesignals9626** | Public test channel (`@username`) |
| **My Billion Forex Trade** | Live channel (Telegram peer id `-1001175415497`, or title `@Forex_Trades_MyBillion`) |

Both use the same parser (`parse_my_billion_forex`) and the same trading rules below.

---

## 2. Signal format (what counts as a trade)

A message is treated as a **trade signal** only if it contains all of:

1. A header: `#SYMBOL | Buy|Sell ENTRY` (action words like `buuuuy` / `sellllll` are accepted)
2. At least one **Target N** line
3. A **Stoploss** line

**Example (SELL):**

```text
#XAUUSD | Sell 4490.00
Target 1 : 4486.00 | Target 2 : 4482.00 | Target 3 : 4476.00
Stoploss : 4494.00
```

**Example (BUY):**

```text
#XAUUSD | Buy 4476.00
Target 1 : 4480.00 | Target 2 : 4484.00 | Target 3 : 4490.00
Stoploss : 4472.00
```

### Parsed fields

| Field | Meaning |
|-------|---------|
| `action` | `BUY` or `SELL` |
| `symbol` | Instrument (e.g. `XAUUSD`; aliases like `GOLD` → `XAUUSD`) |
| `entry` | **Exact** entry price (same as `entry_min` / `entry_max`) |
| `sl` | Stop loss from the message |
| `tp` | List of targets in message order: Target 1, Target 2, Target 3, … |
| `source` | Always `MYBILLIONFOREX` |

### Direction checks (parser rejects invalid geometry)

- **BUY:** `sl < entry` and every `tp > entry`
- **SELL:** `sl > entry` and every `tp < entry`

### Ignored messages

Posts that do **not** match the header + targets + stoploss pattern are skipped (no trade), for example:

- “Target achieved” / profit recap posts
- Analysis or chat without a full signal shape

---

## 3. End-to-end pipeline

When a new Telegram message arrives:

```
Receive message
    → Channel registered?
    → Looks like My Billion trade text?
    → Duplicate Telegram message id?  → skip
    → Parse signal
    → Map symbol to broker (e.g. XAUUSD → XAUUSD.s)
    → Validate structure (action, SL/TP logic)
    → Validate entry vs current market price
    → Calculate lot size (fixed 0.01 per leg for these channels)
    → Duplicate signal fingerprint (6 h window)?  → skip
    → Notify approval → Submit MT5 placement (background thread)
    → Start TP monitor (breakeven + pending management)
```

Notifications are sent to your Telegram **Saved Messages** (`me`).

---

## 4. How trades are placed (legs)

### One leg per target

- The bot places **one MT5 order per TP** in the signal (typically **3 legs** for Target 1 / 2 / 3).
- All legs share:
  - The same **entry** (exact price from the signal)
  - The same **SL**
  - The same **trade magic** (unique per Telegram message — ties legs to one signal)

Each leg gets its own **TP** (Leg 1 → Target 1, Leg 2 → Target 2, Leg 3 → Target 3).

### Lot size

For My Billion channels, lot sizing is **fixed**, not risk-based:

- **0.01 lot per leg** (configurable default in risk rules; not driven by `FIXED_RISK_USD` for these channels)
- If the signal has 3 targets and all fill: **0.03 total lots** maximum for that signal

`FIXED_RISK_USD` in `.env` applies only to channels marked `risk_based: true` (none of the current channels).

### Order types (entry execution)

The bot uses an **exact entry** model: `entry_min == entry_max ==` posted entry.

| Situation | BUY | SELL |
|-----------|-----|------|
| Price **above** entry (has not pulled back to entry) | **BUY LIMIT** at posted entry | **SELL LIMIT** at posted entry |
| Price **between entry and SL** (setup still valid) | **MARKET** buy | **MARKET** sell |
| Spread **straddles** entry (bid at/under entry, ask above for buy, etc.) | **MARKET** buy | **MARKET** sell |
| Price **at or past SL** (setup invalid) | **Rejected** | **Rejected** |

MT5 maps pending types to **LIMIT** or **STOP** depending on whether the entry price is above or below the current quote.

If Telegram already approved a **market** entry but the first leg fails as limit/pending, the bot may **retry that leg as market** (when the pipeline had validated in-zone entry).

---

## 5. Stop loss and take profit on placement

- **SL:** Same value on every leg — taken **exactly** from the signal (`Stoploss : …`).
- **TP:** Each leg’s TP is the corresponding **Target N** from the message (in order).
- Stops are normalized to the broker symbol’s **digit precision** before send.

The bot does **not** widen SL or move TP at placement; later changes are only via the TP monitor (breakeven) described below.

---

## 6. After placement — TP monitor (core My Billion rules)

A background **TP monitor** runs for each successfully placed signal. It uses two price levels derived from the signal:

| Level | My Billion mapping |
|-------|---------------------|
| **Breakeven trigger** | **Target 1** (first TP in the list) |
| **Cancel pendings trigger** | **Target 2** (second TP in the list) |

If price reaches **Target 2** while entry orders are still **not filled** (pending only), those unfilled orders are **removed**. This is different from “single-TP” channels where the same level would both move to BE and cancel pendings.

### 6.1 Target 1 reached → breakeven on open legs

When price **touches Target 1** (or exposure drops because the first leg closed at TP1):

1. **Move SL to breakeven** on all **open positions** with this signal’s magic number.
2. Breakeven price = position open price ± **1 point** (small buffer for spread/commission).
3. **Unfilled pending legs stay active** — they are **not** cancelled at Target 1.

### 6.2 Target 2 reached → cancel unfilled pendings

When price **touches Target 2**:

1. **Cancel all unfilled pending orders** for this signal (same symbol + magic) — legs that never got an entry are removed.
2. Open positions that already filled keep running with their own TP/SL until closed by broker, breakeven, or their leg TP (e.g. Leg 3 can still aim for Target 3).

### 6.3 Target 2 hit before any fill

If orders are still **pending** and price reaches **Target 2** **before** any position opens:

- Pending orders for that signal are **cancelled** (setup considered “passed” without entry).
- The monitor stops for that signal.

### 6.4 All positions closed

If every position for the magic is closed (SL, TP, or manual) and none remain for several poll cycles:

- Remaining pendings for that signal are **cancelled**.
- The monitor stops.

### 6.5 Monitoring details

- Poll interval: about **1–2 seconds** on live ticks.
- For **limit/pending** entries, the monitor **waits until at least one leg fills** before watching Target 1 (unless far target is hit first while waiting).
- TP touch uses bid/ask appropriate to **BUY** vs **SELL**.

---

## 7. “Close the trade at” messages (manual SL trail)

The channel sometimes posts instructions like:

```text
Everyone Close The Trade At 4496.00
```

Often as a **reply** to the original `#XAUUSD | Buy …` signal. The bot parses the numeric price and **tightens SL** on open My Billion positions (and pendings with SL), after validation.

### 7.1 Parsing

- Detects phrases such as `close the trade at 4496` (case-insensitive, markdown stripped).
- **Symbol / direction** come from:
  - The same message if it includes `#SYMBOL | Buy/Sell`, or
  - The **replied-to** signal (recommended).

If there is no symbol in the message or reply, the bot scans **all open My Billion** positions/pendings.

### 7.2 Validation (must pass before SL is changed)

| Side | New SL vs current SL | Market vs new SL |
|------|----------------------|------------------|
| **BUY** | New SL **must be higher** than current SL (e.g. 4496 > 4492) | Market **must be above** new SL (price still in profit) |
| **SELL** | New SL **must be lower** than current SL | Market **must be below** new SL |

**Example (BUY):** Current SL 4492, channel says close at **4496**, market **4498** → SL updated to **4496**.

**Example (SELL):** Current SL 4490, channel says close at **4480**, market **4475** → SL updated to **4480**.

If validation fails for a leg (SL not improved, or market on wrong side of new SL), that leg is **skipped** and logged; other legs may still update.

### 7.3 What gets updated

- Open **positions** with My Billion magic (`9_000_000` … `9_065_535`).
- Unfilled **pending orders** with the same magic (SL modified on the order).
- **TP is left unchanged** on each leg.

---

## 8. Trade identity (magic numbers)

Each Telegram post gets a stable **magic number** shared by all its legs:

- Derived from: chat id + message id + source (`MYBILLIONFOREX`)
- Base offset: `9_000_000` for My Billion source

This keeps SL/TP management, breakeven, and pending cancellation scoped to **one signal**, not mixed with other posts.

---

## 9. Duplicate protection

| Check | Window | What it blocks |
|-------|--------|----------------|
| Telegram `(chat_id, message_id)` | Session memory (bounded) | Re-processing the **same post** if Telegram redelivers it |
| Signal fingerprint `(action, symbol, entry, SL, TPs…)` | **6 hours** | A **second post** with identical trade parameters shortly after the first |

A channel may repost the same text **later** as a new message id; that is allowed. Identical parameters within 6 hours are rejected as duplicate.

---

## 10. Rejection reasons (no trade placed)

| Stage | Typical reason |
|-------|----------------|
| Parser | Not a trade-shaped message; wrong SL/TP vs entry |
| Validation | Missing fields; SL on wrong side of entry; TP on wrong side |
| Entry zone | Price already at or beyond SL |
| Risk / lot | (My Billion) rare — fixed lot should always place unless broker rejects |
| Duplicate | Same fingerprint within 6 h |
| MT5 | Symbol missing; market closed; order send failed |

Rejected signals can be logged to trade analytics when `TRADE_ANALYTICS_ENABLED=true`.

---

## 11. Configuration (`.env`)

| Variable | Role |
|----------|------|
| `API_ID` / `API_HASH` | Telegram login |
| `LOT_SIZE` | Default lot fallback (global) |
| `FIXED_RISK_USD` | Used for **risk-based** channels only (not current My Billion feeds) |
| `TRADE_ANALYTICS_ENABLED` | Log trades / rejections |

Channels themselves are defined in `src/config/settings.py` (`CHANNELS` list).

---

## 12. Quick reference — My Billion SELL example

Signal:

```text
#XAUUSD | Sell 4490.00
Target 1 : 4486.00 | Target 2 : 4482.00 | Target 3 : 4476.00
Stoploss : 4494.00
```

| Step | Behavior |
|------|----------|
| Place | 3 legs @ 4490, SL 4494, TPs 4486 / 4482 / 4476, 0.01 lot each |
| Price hits **4486** (Target 1) | BE on filled legs; pendings at 4490 **remain** |
| Price hits **4482** (Target 2) | Cancel any unfilled pendings at 4490 |
| Leg 1 closes at 4486 | BE applied on remaining open legs when monitor detects TP1 / exposure drop |

---

## 13. Source files (for developers)

| Topic | Module |
|-------|--------|
| Signal parsing | `src/parsers/my_billion_forex.py` |
| Channel routing | `src/parsers/channel_manager.py` |
| Entry vs market | `src/risk_management/entry_validator.py` |
| Signal validation | `src/risk_management/validator.py` |
| Lot sizing | `src/risk_management/lot_calculator.py` |
| Order placement & TP monitor | `src/meta/trader.py` |
| Telegram handler | `src/telegram/client.py` |
| Settings | `src/config/settings.py` |

---

*Last updated to match the two-channel My Billion setup (`collectivesignals9626` + My Billion Forex Trade).*
