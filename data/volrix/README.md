Drop Volrix CSV or JSON exports here.

Expected columns (any of these names work):

- datetime / timestamp / date+time
- open, high, low, close
- optional: volume, symbol

Then:

```bash
python -m backtest.analyze --symbol BANKNIFTY --csv data/volrix/your_file.csv
```
