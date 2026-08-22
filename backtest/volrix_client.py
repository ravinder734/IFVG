"""
Volrix MCP client for NIFTY / BANKNIFTY history.

Auth: OAuth access token in VOLRIX_ACCESS_TOKEN (after you connect Volrix in Cursor).
Transport: Streamable HTTP at https://mcp.volrix.ai/mcp
Legacy docs still mention https://mcp.volrix.ai/sse — Cursor should use /mcp.
"""
from __future__ import annotations

import datetime as dt
import json
import os
from typing import Any, Dict, Iterable, List, Optional, Tuple
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from backtest.loaders import row_to_candle

MCP_URL = os.getenv("VOLRIX_MCP_URL", "https://mcp.volrix.ai/mcp")
GATEWAY_URL = os.getenv("VOLRIX_GATEWAY_URL", "https://mcp.volrix.ai")
API_HEALTH_URL = os.getenv("VOLRIX_API_URL", "https://api.volrix.ai")

RESEARCH_START = dt.date(2025, 1, 1)


def research_end() -> dt.date:
    return dt.date.today()


def research_window() -> Tuple[dt.date, dt.date]:
    return RESEARCH_START, research_end()


class VolrixAuthError(RuntimeError):
    pass


class VolrixClient:
    def __init__(self, access_token: Optional[str] = None, mcp_url: str = MCP_URL, timeout: int = 60):
        self.access_token = (access_token or os.getenv("VOLRIX_ACCESS_TOKEN") or "").strip()
        self.mcp_url = mcp_url.rstrip("/")
        self.timeout = timeout
        self.session_id: Optional[str] = None

    def _headers(self, extra: Optional[dict] = None) -> dict:
        h = {
            "Accept": "application/json, text/event-stream",
            "Content-Type": "application/json",
        }
        if self.access_token:
            h["Authorization"] = f"Bearer {self.access_token}"
        if self.session_id:
            h["mcp-session-id"] = self.session_id
        if extra:
            h.update(extra)
        return h

    def _post(self, payload: dict) -> dict:
        body = json.dumps(payload).encode("utf-8")
        req = Request(self.mcp_url, data=body, headers=self._headers(), method="POST")
        try:
            with urlopen(req, timeout=self.timeout) as resp:
                sid = resp.headers.get("mcp-session-id")
                if sid:
                    self.session_id = sid
                raw = resp.read().decode("utf-8")
        except HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            if e.code in (401, 403):
                raise VolrixAuthError(raw or e.reason)
            raise RuntimeError(f"Volrix HTTP {e.code}: {raw}") from e
        except URLError as e:
            raise RuntimeError(f"Volrix network error: {e}") from e
        return _decode_mcp_body(raw)

    def initialize(self) -> dict:
        result = self._post(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-03-26",
                    "capabilities": {},
                    "clientInfo": {"name": "ifvg-volrix-tests", "version": "1.0"},
                },
            }
        )
        self._post(
            {
                "jsonrpc": "2.0",
                "method": "notifications/initialized",
                "params": {},
            }
        )
        return result

    def call_tool(self, name: str, arguments: dict) -> Any:
        if not self.session_id:
            self.initialize()
        resp = self._post(
            {
                "jsonrpc": "2.0",
                "id": 2,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }
        )
        if "error" in resp:
            raise RuntimeError(resp["error"])
        return unwrap_tool_result(resp.get("result", resp))

    def available_duration(self, symbol: str, segment: str = "spot") -> dict:
        raw = self.call_tool(
            "available_duration",
            {"symbol": symbol.upper(), "segment": segment},
        )
        return raw if isinstance(raw, dict) else {"raw": raw}

    def fetch_data(
        self,
        symbol: str,
        start: dt.date,
        end: dt.date,
        timeframe: str = "5m",
        segment: str = "spot",
    ) -> List[dict]:
        """Fetch OHLC via the Volrix `data` tool. Tries a few argument aliases."""
        attempts = [
            {
                "symbol": symbol.upper(),
                "start": start.isoformat(),
                "end": end.isoformat(),
                "timeframe": timeframe,
                "segment": segment,
            },
            {
                "symbol": symbol.upper(),
                "from_date": start.isoformat(),
                "to_date": end.isoformat(),
                "interval": timeframe,
                "segment": segment,
            },
            {
                "symbol": symbol.upper(),
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "timeframe": timeframe,
            },
        ]
        last_err = None
        for args in attempts:
            try:
                raw = self.call_tool("data", args)
                candles = normalize_volrix_candles(raw, symbol=symbol)
                if candles:
                    return candles
                if raw not in (None, {}, []):
                    last_err = RuntimeError(f"unparsed payload keys={list(raw)[:8] if isinstance(raw, dict) else type(raw)}")
            except Exception as e:  # try next alias set
                last_err = e
                continue
        if last_err:
            raise last_err
        return []

    def fetch_range_chunked(
        self,
        symbol: str,
        start: dt.date,
        end: dt.date,
        timeframe: str = "5m",
        segment: str = "spot",
        chunk_days: int = 31,
    ) -> List[dict]:
        candles: List[dict] = []
        cur = start
        while cur <= end:
            nxt = min(end, cur + dt.timedelta(days=chunk_days - 1))
            part = self.fetch_data(symbol, cur, nxt, timeframe=timeframe, segment=segment)
            candles.extend(part)
            cur = nxt + dt.timedelta(days=1)
        candles.sort(key=lambda c: c["time"])
        return candles


def _decode_mcp_body(raw: str) -> dict:
    raw = (raw or "").strip()
    if not raw:
        return {}
    if raw.startswith("event:") or "data:" in raw.split("\n", 1)[0] or raw.startswith("data:"):
        chunks = []
        for line in raw.splitlines():
            if line.startswith("data:"):
                chunks.append(line[5:].strip())
        raw = "\n".join(chunks) or raw
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw": raw}


def unwrap_tool_result(result: Any) -> Any:
    if not isinstance(result, dict):
        return result
    if "structuredContent" in result:
        return result["structuredContent"]
    content = result.get("content")
    if isinstance(content, list) and content:
        texts = []
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                texts.append(item.get("text") or "")
        blob = "\n".join(texts).strip()
        if blob:
            try:
                return json.loads(blob)
            except json.JSONDecodeError:
                return blob
    return result.get("data", result)


def month_chunks(start: dt.date, end: dt.date) -> List[Tuple[dt.date, dt.date]]:
    out = []
    y, m = start.year, start.month
    cursor = start
    while cursor <= end:
        if m == 12:
            nxt_month = dt.date(y + 1, 1, 1)
        else:
            nxt_month = dt.date(y, m + 1, 1)
        chunk_end = min(end, nxt_month - dt.timedelta(days=1))
        out.append((cursor, chunk_end))
        cursor = nxt_month
        y, m = cursor.year, cursor.month
    return out


def clip_window(available: dict, start: dt.date, end: dt.date) -> Tuple[dt.date, dt.date]:
    """Intersect requested window with Volrix available_duration payload."""
    a0 = _parse_avail_date(available, ("start", "from", "from_date", "min_date", "available_from"))
    a1 = _parse_avail_date(available, ("end", "to", "to_date", "max_date", "available_to"))
    lo = max(start, a0) if a0 else start
    hi = min(end, a1) if a1 else end
    if lo > hi:
        raise ValueError(f"empty intersection requested={start}..{end} available={a0}..{a1}")
    return lo, hi


def _parse_avail_date(payload: dict, keys: Iterable[str]) -> Optional[dt.date]:
    if not isinstance(payload, dict):
        return None
    nested = payload.get("data") if isinstance(payload.get("data"), dict) else payload
    for k in keys:
        v = nested.get(k) if isinstance(nested, dict) else None
        if v:
            try:
                return dt.date.fromisoformat(str(v)[:10])
            except ValueError:
                continue
    return None


def normalize_volrix_candles(payload: Any, symbol: Optional[str] = None) -> List[dict]:
    rows: List[Any] = []
    if isinstance(payload, list):
        rows = payload
    elif isinstance(payload, dict):
        for key in ("candles", "data", "rows", "ohlc", "bars", "result"):
            val = payload.get(key)
            if isinstance(val, list):
                rows = val
                break
            if isinstance(val, dict):
                inner = val.get("candles") or val.get("data") or val.get("rows")
                if isinstance(inner, list):
                    rows = inner
                    break
        if not rows and {"open", "high", "low", "close"} <= {k.lower() for k in payload.keys()}:
            rows = [payload]
    candles = []
    for raw in rows:
        if not isinstance(raw, dict):
            continue
        c = row_to_candle(raw, symbol_filter=symbol)
        if c:
            candles.append(c)
    candles.sort(key=lambda x: x["time"])
    return candles


def gateway_auth_required() -> Dict[str, Any]:
    """Unauthenticated ping used by unit tests (no token)."""
    req = Request(
        MCP_URL,
        headers={"Accept": "application/json"},
        method="GET",
    )
    try:
        with urlopen(req, timeout=20) as resp:
            code = getattr(resp, "status", 200)
            body = resp.read().decode("utf-8")
    except HTTPError as e:
        code = e.code
        body = e.read().decode("utf-8", errors="replace")
    try:
        parsed = json.loads(body) if body else {}
    except json.JSONDecodeError:
        parsed = {"raw": body}
    return {"status_code": code, "body": parsed}


def api_health() -> dict:
    req = Request(API_HEALTH_URL, headers={"Accept": "application/json"}, method="GET")
    with urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))
