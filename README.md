# IFVG — Nifty / BankNifty trading system

Standalone **IFVG + Body Break** engine for **NIFTY** and **BANKNIFTY** 5-minute
spot, plus a Volrix/CSV backtester and Hostinger VPS paper runner.

This is **not** a profit guarantee. The research loop picks filters that looked
best on a **train** split and reports the **holdout**. Paper-trade on the VPS
before any live orders.

## What you get

| Piece | Role |
|-------|------|
| `ml/dragon/dragon_ifvg_strategy.py` | Live/paper engine (Dhan adapter, 1 trade/symbol, flat 15:20 IST) |
| `backtest/` | Volrix/Yahoo loader + conservative bar replay + walk-forward grid |
| `scripts/run_dual.py` | Start both indices (paper default) |
| `deploy/HOSTINGER.md` | VPS systemd install |

## Strategy (spot → ATM option)

| Item | Rule |
|------|------|
| CE | BearFVG (`C1.low > C3.high`) + later **green close** above C2 body top |
| PE | BullFVG (`C3.low > C1.high`) + later **red close** below C2 body bottom |
| SL | Mid-FVG C2 body (touch exit). Same-bar SL+target → **SL wins** in backtests |
| Target | Nearest unmitigated structure, ≥ min distance and ≥ min R:R |
| Session | Entries until `IFVG_LAST_ENTRY` (default 14:30); force flat 15:20 |
| Risk | 1 open trade/symbol; daily trade cap; daily loss halt |

## Research (Volrix sample)

Put BankNifty/Nifty exports in `data/volrix/` (datetime, open, high, low, close).
A tiny format sample lives in `data/samples/volrix_banknifty_sample.csv`.

If no file is present, the analyzer downloads recent Yahoo 5-minute bars
(`^NSEBANK` / `^NSEI`) as a stand-in.

```bash
pip install -r requirements.txt
python -m backtest.analyze --symbol BANKNIFTY
python -m backtest.analyze --symbol NIFTY --csv data/volrix/nifty.csv
```

See `docs/VOLRIX_MCP.md` for connecting Volrix in Cursor (`.cursor/mcp.json` →
`https://mcp.volrix.ai/mcp`, OAuth). Fetch tests cover **2025-01-01 → today**:

```bash
python -m unittest tests.test_volrix_mcp -v
# after OAuth:
export VOLRIX_ACCESS_TOKEN='…'
python -m backtest.fetch_volrix --symbols BANKNIFTY,NIFTY
```

## Paper on Hostinger

See `deploy/HOSTINGER.md`. Short version:

```bash
python scripts/run_dual.py --symbols BANKNIFTY,NIFTY --poll-only
```

Live orders require `--live` **and** `I_UNDERSTAND_LIVE_TRADING=1`. The broker
module in this repo is a **paper stub** until you wire the real Dhan SDK.

## Tests

```bash
python -m unittest tests.test_ifvg_strategy tests.test_ws_feed tests.test_backtest tests.test_volrix_mcp -v
```
