"""
Fetch NIFTY / BANKNIFTY from Volrix MCP for the research window
2025-01-01 → today. Requires VOLRIX_ACCESS_TOKEN.

  VOLRIX_ACCESS_TOKEN=... python -m backtest.fetch_volrix
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backtest.volrix_client import (  # noqa: E402
    VolrixAuthError,
    VolrixClient,
    clip_window,
    month_chunks,
    research_window,
)


def _write_csv(path: str, candles: list) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(
            fh, fieldnames=["datetime", "open", "high", "low", "close", "volume"]
        )
        w.writeheader()
        for c in candles:
            w.writerow(
                {
                    "datetime": c["time"].strftime("%Y-%m-%d %H:%M:%S"),
                    "open": c["open"],
                    "high": c["high"],
                    "low": c["low"],
                    "close": c["close"],
                    "volume": c.get("volume", 0),
                }
            )


def fetch_symbol(client: VolrixClient, symbol: str, out_dir: str) -> dict:
    start, end = research_window()
    avail = {}
    try:
        avail = client.available_duration(symbol)
        start, end = clip_window(avail, start, end)
    except Exception as e:
        avail = {"warning": str(e)}
    candles = []
    for a, b in month_chunks(start, end):
        part = client.fetch_data(symbol, a, b, timeframe="5m", segment="spot")
        candles.extend(part)
    candles.sort(key=lambda c: c["time"])
    csv_path = os.path.join(out_dir, f"{symbol.lower()}_5m.csv")
    if candles:
        _write_csv(csv_path, candles)
    return {
        "symbol": symbol,
        "requested": {"start": "2025-01-01", "end": str(__import__("datetime").date.today())},
        "used_window": {"start": str(start), "end": str(end)},
        "available_duration": avail,
        "bars": len(candles),
        "first": candles[0]["time"].isoformat(sep=" ") if candles else None,
        "last": candles[-1]["time"].isoformat(sep=" ") if candles else None,
        "csv": csv_path if candles else None,
    }


def main(argv=None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--symbols", default="BANKNIFTY,NIFTY")
    p.add_argument("--out", default=os.path.join(ROOT, "data", "volrix"))
    args = p.parse_args(argv)
    if not os.getenv("VOLRIX_ACCESS_TOKEN"):
        print("Set VOLRIX_ACCESS_TOKEN (complete Volrix OAuth in Cursor first).", file=sys.stderr)
        return 2
    client = VolrixClient()
    reports = []
    for sym in [s.strip().upper() for s in args.symbols.split(",") if s.strip()]:
        print(f"Fetching {sym} …", flush=True)
        try:
            reports.append(fetch_symbol(client, sym, args.out))
        except VolrixAuthError as e:
            print(f"AUTH failed: {e}", file=sys.stderr)
            return 3
        print(json.dumps(reports[-1], indent=2, default=str), flush=True)
    os.makedirs(os.path.join(ROOT, "data", "reports"), exist_ok=True)
    with open(os.path.join(ROOT, "data", "reports", "volrix_fetch.json"), "w") as fh:
        json.dump(reports, fh, indent=2, default=str)
    return 0 if all(r["bars"] > 0 for r in reports) else 1


if __name__ == "__main__":
    raise SystemExit(main())
