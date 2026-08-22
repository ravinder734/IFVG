"""
ifvg_ml.py
==========
Optional ML assist for target ranking.

If a trained model artifact is absent, this class is a no-op scorer
so the structural target path remains the source of truth.
"""
from __future__ import annotations

import logging
from typing import Optional

log = logging.getLogger("ifvg_ml")


class IFVGTargetModel:
    def __init__(self, symbol: str):
        self.symbol = symbol.upper()
        self.ready = False
        log.info("IFVGTargetModel(%s): no artifact loaded — structural targets only", self.symbol)

    def score_target(self, features: dict) -> Optional[float]:
        """Return confidence 0..1, or None when model unavailable."""
        return None
