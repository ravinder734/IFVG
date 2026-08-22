"""Performance metrics for IFVG backtests."""
from __future__ import annotations

from typing import Dict, List

from backtest.simulator import TradeResult


def summarize(trades: List[TradeResult]) -> Dict:
    if not trades:
        return {
            "trades": 0,
            "wins": 0,
            "losses": 0,
            "win_rate": 0.0,
            "net_pts": 0.0,
            "avg_pts": 0.0,
            "profit_factor": 0.0,
            "max_drawdown_pts": 0.0,
            "expectancy_pts": 0.0,
            "rupees_index": 0.0,
            "rupees_option_approx": 0.0,
        }
    nets = [t.pts_net for t in trades]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    gross_win = sum(wins)
    gross_loss = abs(sum(losses))
    pf = (gross_win / gross_loss) if gross_loss else (999.0 if gross_win else 0.0)
    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    for x in nets:
        equity += x
        peak = max(peak, equity)
        max_dd = min(max_dd, equity - peak)
    return {
        "trades": len(trades),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": round(100.0 * len(wins) / len(trades), 2),
        "net_pts": round(sum(nets), 2),
        "avg_pts": round(sum(nets) / len(trades), 2),
        "profit_factor": round(pf, 2),
        "max_drawdown_pts": round(max_dd, 2),
        "expectancy_pts": round(sum(nets) / len(trades), 2),
        "rupees_index": round(sum(t.rupees_index for t in trades), 2),
        "rupees_option_approx": round(sum(t.rupees_option_approx for t in trades), 2),
    }


def split_by_time(trades: List[TradeResult], cutoff_ratio: float = 0.7):
    n = len(trades)
    if n < 4:
        return trades, []
    k = max(1, int(n * cutoff_ratio))
    return trades[:k], trades[k:]
