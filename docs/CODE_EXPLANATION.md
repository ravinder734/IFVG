# Full Code Explanation — Dragon IFVG + Body Break

## What this system does

It watches **NIFTY / BANKNIFTY spot** on **5-minute candles**, detects an
**Inversion Fair Value Gap (IFVG) + Body Break**, and trades the corresponding
ATM option (CE or PE). One open position per symbol; everything is flat by
**15:20 IST**.

---

## Strategy rules (market logic)

### Fair Value Gap (FVG)

Over three consecutive candles `C1 → C2 → C3`:

| Type | Condition | Meaning |
|------|-----------|---------|
| **BullFVG** | `C3.low > C1.high` | Real gap up (no overlap) |
| **BearFVG** | `C1.low > C3.high` | Real gap down (no overlap) |

`C2` is the “middle” impulsive candle. Its **body** defines the stop.

### Entry (Body Break)

| Side | Setup | Trigger |
|------|-------|---------|
| **CE** | BearFVG | Later **green** candle closes **above** C2 body top |
| **PE** | BullFVG | Later **red** candle closes **below** C2 body bottom |

Trigger may be C4, C5, … within `IFVG_FWD_SCAN` (30) bars of the FVG.
Each gap zone is consumed once per session so the same IFVG is not re-traded.

### Stop loss

SL = C2 body extreme:

- CE → `min(C2.open, C2.close)` (body low)
- PE → `max(C2.open, C2.close)` (body high)

Exit when the spot candle **touches** SL (`low <= SL` for CE, `high >= SL` for PE).

### Target (side-aware + R:R)

Nearest **unmitigated** structural level beyond entry (≥ `MIN_TARGET_PTS` = 20)
that also clears **min R:R = 1.0** vs mid-FVG SL:

| Side | Valid magnets |
|------|----------------|
| **CE** | BSL, Bearish OB, unfilled BearFVG / GapFill, PDH |
| **PE** | SSL, Bullish OB, unfilled BullFVG / GapFill, PDL |

If the structural resolver is unavailable, fall back to swing high/low pivots
with the same min-distance + R:R gates.

### Session controls

- Market window: 09:15 – 15:30
- Last new entry: 15:00
- Force flat: 15:20 (or `force_close_ifvg_*.flag`)

---

## Module map

| File | Role |
|------|------|
| `dragon_ifvg_strategy.py` | Engine: candles, signals, orders, trade state, poll/WS loop |
| `dhan_client.py` | Broker/market adapter (paper fills + mock LTPs for offline use) |
| `ifvg_target.py` | Structural target + SL helpers |
| `ifvg_ml.py` | Optional ML scorer (no-op without a trained artifact) |
| `features/ws_feed.py` | WebSocket LTP cache interface |
| `config/settings.py` | Credentials / dashboard URL from env |

---

## Engine flow

```
startup
  ├─ load lot size, credentials, optional ML model
  ├─ seed historical 5m candles (warm start)
  ├─ cache nearest expiry
  └─ start WS feed (unless --poll-only)

loop / on tick
  ├─ bucket ticks into 5m OHLC (CandleBuilder)
  └─ on candle close → on_candle_close()
        ├─ warmup check
        ├─ force-exit / SL / target management if in trade
        ├─ detect_ifvg_signal() on today's session bars
        ├─ resolve_target()
        ├─ pick ATM strike + option security id
        ├─ size qty from dashboard capital
        └─ BUY → Trade.open(); mark zone consumed
```

### `CandleBuilder`

Aggregates tick prices into fixed 5-minute buckets. Thread-locked so WS ticks
and the poll loop cannot corrupt the same bar. When WS is primary, the poll
loop **does not** also push spot ticks (fixes double-candle bug).

### `detect_ifvg_signal`

1. Restrict FVG search to today’s session bars (excluding the trigger candle).
2. On a green close → scan newest BearFVGs for body-top break → CE.
3. On a red close → scan newest BullFVGs for body-bot break → PE.
4. Skip zones already in `consumed_zones`.

### `Trade`

Holds one live position. Option SL/target are approximated from spot distance
with a 0.5 delta factor for dashboard display. PnL status is refreshed while
open. On close: SELL order, JSON trade log, unsubscribe option feed, reset.

### Capital sizing

`calc_lots_from_capital` reads `/api/capital` and floors lots so
`premium * lot_qty * lots ≤ available` (minimum 1 lot). `--qty` overrides.

---

## Bugs fixed vs original `/root/nifty-ai` script

1. **Hardcoded `/root/nifty-ai` paths** → portable `NIFTY_AI_ROOT` / repo-relative.
2. **WS + REST both pushed into `CandleBuilder`** → WS-primary mode; poll-only fallback; candle lock.
3. **Security-id str/int mismatch** on WS ticks → always compare as `str`.
4. **`consumed_zones` never cleared overnight** → `_ensure_session()` resets daily.
5. **Option stay subscribed after exit** → `unsubscribe` on close.
6. **Force-close flag never deleted** → cleared after FORCE_CLOSE.
7. **`calc_lots_from_capital` defined but unused** → wired into entry sizing.
8. **`MIN_TARGET_PTS` / `SWING_STRENGTH` unused** → applied in target + swing pivots.
9. **SL used strict `<` / `>`** → inclusive touch (`<=` / `>=`).
10. **Status LTP/PnL stale while open** → `Trade.update_mark`.
11. **`Trade.close` called `self.__init__()`** → explicit `reset()`.
12. **Signal gate `n < 5` blocked valid 4-bar PE setups** → require 4 bars from session start.
13. **Timezone-aware vs naive candle times** → normalize in builder / seed / PDH.

---

## How to validate

```bash
pip install -r requirements.txt
python3 -m unittest tests.test_ifvg_strategy -v
```

Paper run (no live orders):

```bash
python3 ml/dragon/dragon_ifvg_strategy.py --symbol NIFTY --paper --poll-only
```
