# Research notes — IFVG on BankNifty / Nifty

Sample used when no Volrix file was in the repo: Yahoo 5-minute `^NSEBANK` and
`^NSEI`, 59 sessions (2026-06-01 → 2026-08-21). Drop your Volrix CSV in
`data/volrix/` and re-run `python -m backtest.analyze`.

Replay rules: same-bar stop wins, round-trip costs (BN 12 pts / Nifty 6 pts),
1 trade/day, daily loss halt.

## BankNifty (strict filters)

| Window | Trades | Win % | Net pts | PF |
|--------|--------|-------|---------|----|
| Train (~70%) | 13 | 46 | +671 | 1.78 |
| Holdout | 2 | 0 | −203 | 0 |
| Full | 16 | 38 | +389 | 1.34 |

Train looks tradable; **holdout does not confirm it**. Too few OOS trades to
call this profitable.

Unfiltered IFVG (no gap/impulse/session cut) lost **~830 pts** on the same
BankNifty file after costs.

## Nifty

Full sample **−71 pts** (11 trades). Not a positive edge on this window.

## Production stance

- Run **paper** on Hostinger.
- Keep large-gap / 09:45–13:30 / 1-trade-day filters (they cut chop).
- Re-run analyze on your full Volrix history before considering live.
