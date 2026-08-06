# IFVG + Body Break Strategy

Standalone Dragon IFVG engine for NIFTY / BANKNIFTY (5-minute spot).

## Layout

```
ml/dragon/
  dragon_ifvg_strategy.py   # main engine
  dhan_client.py            # broker/market-data adapter (paper-capable)
  ifvg_target.py            # structural target resolver
  ifvg_ml.py                # optional ML assist (no-op without artifact)
config/settings.py
features/ws_feed.py
tests/test_ifvg_strategy.py
```

## Run (paper)

```bash
python -m ml.dragon.dragon_ifvg_strategy --symbol NIFTY --paper
# or
python ml/dragon/dragon_ifvg_strategy.py --symbol NIFTY --paper --poll-only
```

## Tests

```bash
pip install -r requirements.txt
python -m unittest tests.test_ifvg_strategy -v
```

## Strategy summary

| Item | Rule |
|------|------|
| CE entry | BearFVG (C1.low > C3.high) + later green close above C2 body top |
| PE entry | BullFVG (C3.low > C1.high) + later red close below C2 body bottom |
| SL | Mid-FVG candle (C2) body — CE: body low, PE: body high (touch exits) |
| Target | Side-aware unmitigated structure (≥ 20 pts, ≥ 1R vs mid-FVG SL): CE→BSL/BearOB/BearFVG/PDH; PE→SSL/BullOB/BullFVG/PDL |
| Risk | 1 open trade/symbol; force flat 15:20 IST |
