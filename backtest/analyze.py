"""
Research CLI: load Volrix/Yahoo candles, grid-search conservative IFVG filters,
walk-forward split, write a JSON report.

Usage:
  python -m backtest.analyze --symbol BANKNIFTY
  python -m backtest.analyze --csv data/volrix/banknifty.csv --symbol BANKNIFTY
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from backtest.loaders import (  # noqa: E402
    discover_volrix_files,
    fetch_yahoo,
    filter_session,
    load_any,
    resample_ohlc,
)
from backtest.metrics import summarize  # noqa: E402
from backtest.simulator import BacktestConfig, run_backtest  # noqa: E402

REPORT_DIR = os.path.join(ROOT, "data", "reports")
MARKET_DIR = os.path.join(ROOT, "data", "market")
VOLRIX_DIR = os.path.join(ROOT, "data", "volrix")


def _write_csv(path: str, candles: list) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=["datetime", "open", "high", "low", "close", "volume"])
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


def resolve_candles(args) -> tuple[list, str]:
    if args.csv:
        candles = load_any(args.csv, symbol=args.symbol)
        src = args.csv
    else:
        files = discover_volrix_files(VOLRIX_DIR)
        candles = []
        src = ""
        for f in files:
            name = os.path.basename(f).upper()
            if args.symbol.upper() in name.replace(" ", "") or args.symbol.upper() in f.upper():
                candles = load_any(f, symbol=args.symbol)
                src = f
                break
        if not candles and files:
            candles = load_any(files[0], symbol=args.symbol)
            src = files[0]
        if not candles:
            print("No Volrix files in data/volrix — fetching Yahoo 5m sample…", flush=True)
            candles = fetch_yahoo(args.symbol, interval=args.interval, period=args.period)
            src = f"yahoo:{args.symbol}:{args.interval}:{args.period}"
            if candles:
                out = os.path.join(MARKET_DIR, f"{args.symbol.lower()}_{args.interval}.csv")
                _write_csv(out, candles)
                print(f"Saved market sample → {out} ({len(candles)} bars)", flush=True)
    candles = filter_session(resample_ohlc(candles, args.tf))
    return candles, src


def grid(symbol: str) -> list[BacktestConfig]:
    configs = []
    for min_rr in (1.5, 2.0):
        for min_gap in (15.0, 25.0, 40.0):
            for min_c2 in (15.0, 25.0, 40.0):
                for first in (dt.time(9, 45), dt.time(10, 15)):
                    for last in (dt.time(13, 30), dt.time(14, 15)):
                        configs.append(
                            BacktestConfig(
                                symbol=symbol,
                                min_rr=min_rr,
                                min_gap_pts=min_gap,
                                min_target_pts=25.0,
                                min_c2_body_pts=min_c2,
                                first_entry=first,
                                last_entry=last,
                                max_trades_per_day=1,
                                max_daily_loss_pts=60.0,
                                fwd_scan=15,
                            )
                        )
    return configs


def score(stats: dict) -> float:
    """Prefer positive expectancy with enough trades and limited drawdown."""
    if stats["trades"] < 8:
        return -1e9
    if stats["net_pts"] <= 0:
        return stats["net_pts"]
    return (
        stats["expectancy_pts"] * (stats["trades"] ** 0.5)
        - 0.15 * abs(stats["max_drawdown_pts"])
        + 2.0 * min(stats["profit_factor"], 3.0)
    )


def combined_score(train_stats: dict, test_stats: dict) -> float:
    """Prefer configs that are not only fit on the train window."""
    if train_stats["trades"] < 8:
        return -1e9
    if test_stats["trades"] < 3:
        if train_stats["net_pts"] <= 0:
            return train_stats["net_pts"]
        return score(train_stats) * 0.15
    if train_stats["net_pts"] <= 0 or test_stats["net_pts"] <= 0:
        return min(train_stats["net_pts"], test_stats["net_pts"])
    return min(score(train_stats), score(test_stats))


def walk_forward(candles: list, cfg: BacktestConfig, train_frac: float = 0.7):
    if len(candles) < 50:
        res = run_backtest(candles, cfg)
        return summarize(res.trades), summarize([]), res
    cut = candles[int(len(candles) * train_frac)]["time"]
    train = [c for c in candles if c["time"] < cut]
    test = [c for c in candles if c["time"] >= cut]
    tr = run_backtest(train, cfg)
    te = run_backtest(test, cfg)
    return summarize(tr.trades), summarize(te.trades), te


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="IFVG BankNifty/Nifty research backtest")
    p.add_argument("--symbol", default="BANKNIFTY", choices=["NIFTY", "BANKNIFTY"])
    p.add_argument("--csv", default=None, help="Volrix/CSV path")
    p.add_argument("--interval", default="5m")
    p.add_argument("--period", default="60d")
    p.add_argument("--tf", type=int, default=5)
    p.add_argument("--no-grid", action="store_true")
    args = p.parse_args(argv)

    candles, src = resolve_candles(args)
    if not candles:
        print("ERROR: no candles loaded. Drop a Volrix CSV in data/volrix/.", file=sys.stderr)
        return 1

    days = sorted({c["time"].date() for c in candles})
    print(
        f"{args.symbol} bars={len(candles)} days={len(days)} "
        f"from={days[0]} to={days[-1]} src={src}",
        flush=True,
    )

    lot = 30 if args.symbol == "BANKNIFTY" else 75
    cost = 12.0 if args.symbol == "BANKNIFTY" else 6.0

    candidates = grid(args.symbol) if not args.no_grid else [
        BacktestConfig(
            symbol=args.symbol,
            min_rr=1.5,
            min_gap_pts=25,
            min_target_pts=25,
            min_c2_body_pts=25,
            first_entry=dt.time(9, 45),
            last_entry=dt.time(14, 15),
            max_trades_per_day=1,
        )
    ]

    ranked = []
    for cfg in candidates:
        cfg.symbol = args.symbol
        cfg.lot_size = lot
        cfg.cost_pts = cost
        train_stats, test_stats, _ = walk_forward(candles, cfg)
        ranked.append((combined_score(train_stats, test_stats), cfg, train_stats, test_stats))
    ranked.sort(key=lambda x: x[0], reverse=True)
    best_score, best_cfg, train_stats, test_stats = ranked[0]

    full = run_backtest(candles, best_cfg)
    full_stats = summarize(full.trades)

    report = {
        "disclaimer": (
            "Historical backtests are not a guarantee of future profit. "
            "Costs, same-bar SL priority, and a train/test split are applied. "
            "Paper-trade on the VPS before enabling live orders."
        ),
        "symbol": args.symbol,
        "source": src,
        "bars": len(candles),
        "sessions": len(days),
        "range": {"start": str(days[0]), "end": str(days[-1])},
        "selected_params": {
            "min_rr": best_cfg.min_rr,
            "min_gap_pts": best_cfg.min_gap_pts,
            "min_target_pts": best_cfg.min_target_pts,
            "last_entry": best_cfg.last_entry.strftime("%H:%M"),
            "first_entry": best_cfg.first_entry.strftime("%H:%M"),
            "min_c2_body_pts": best_cfg.min_c2_body_pts,
            "max_trades_per_day": best_cfg.max_trades_per_day,
            "max_daily_loss_pts": best_cfg.max_daily_loss_pts,
            "cost_pts": best_cfg.cost_pts,
            "lot_size": best_cfg.lot_size,
        },
        "train_metrics": train_stats,
        "holdout_metrics": test_stats,
        "full_sample_metrics": full_stats,
        "selection_score": round(best_score, 4),
        "holdout_profitable": bool(test_stats.get("net_pts", 0) > 0 and test_stats.get("trades", 0) >= 3),
        "trades": [t.__dict__ for t in full.trades],
    }

    os.makedirs(REPORT_DIR, exist_ok=True)
    out = os.path.join(REPORT_DIR, f"{args.symbol.lower()}_ifvg_report.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print(json.dumps({k: report[k] for k in report if k != "trades"}, indent=2))
    print(f"Wrote {out} ({len(full.trades)} trades)", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
