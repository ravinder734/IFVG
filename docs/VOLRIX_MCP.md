# Connect Volrix MCP in Cursor

Volrix holds **NIFTY** and **BANKNIFTY** derivatives history. This repo talks to it
through the **Volrix MCP server**. This Cloud Agent session does **not** have
your Volrix OAuth login, so history fetch tests skip unless you set
`VOLRIX_ACCESS_TOKEN`.

Official docs: [volrix.ai/docs](https://volrix.ai/docs)  
Account / client setup: [app.volrix.ai](https://app.volrix.ai) → **Connect your client**

## 1. Prerequisites

1. Create / log in at [volrix.ai](https://volrix.ai)
2. Keep an **active Volrix plan** (free plans often only expose the last 6 months;
   Jan 2025 → today needs a plan that includes that window — check with
   `available_duration`)
3. Cursor Desktop or Cursor Web with MCP enabled

## 2. Add the server in Cursor

This repo already ships `.cursor/mcp.json`:

```json
{
  "mcpServers": {
    "volrix": {
      "url": "https://mcp.volrix.ai/mcp"
    }
  }
}
```

**Current transport is Streamable HTTP at `/mcp`.** Older Volrix pages mention
`https://mcp.volrix.ai/sse`. If `/mcp` fails in your client, try:

```json
"url": "https://mcp.volrix.ai/sse"
```

### Cursor Desktop

1. Open this repo
2. **Cursor Settings → MCP** (or **Customize → MCP**)
3. Confirm **volrix** is listed and enabled
4. On first use, complete the **OAuth** popup (Volrix account)
5. If the token expires: disable/enable the server, or Disconnect → Connect, to refresh

### Cursor Web / Cloud Agents

1. Same `mcp.json` is enough for project-scoped MCP
2. Authenticate when Cursor prompts
3. Team admins can also pin Volrix under **Dashboard → Integrations & MCP** so
   Cloud Agents can call it

OAuth discovery (for debugging):

- Issuer: `https://api.volrix.ai`
- Authorize: `https://api.volrix.ai/oauth/authorize`
- Token: `https://api.volrix.ai/oauth/token`
- Scope: `mcp`

Unauthenticated `GET https://mcp.volrix.ai/mcp` returns **401**
`authorization_required`. That is expected.

## 3. Tools we use for data

| Tool | Purpose |
|------|---------|
| `available_duration` | Date range Volrix actually has for NIFTY / BANKNIFTY |
| `data` | Historical candles for a symbol / segment / timeframe |
| `day_data` | One session: spot, futures, expiry, option chain |
| `user_plan_info` | Quota / how far back your plan can read |

After connecting, in chat say:

```
Using Volrix MCP: call available_duration for BANKNIFTY and NIFTY spot.
Then fetch 5-minute data from 2025-01-01 to today.
Save CSVs under data/volrix/.
```

## 4. Unit tests (Jan 2025 → today)

Always (no Volrix login):

```bash
python -m unittest tests.test_volrix_mcp -v
```

This checks:

- Research window is **2025-01-01 through today**
- Candle JSON from Volrix-shaped payloads parses
- Live ping: MCP gateway requires OAuth (401)
- Live ping: `https://api.volrix.ai` health

**Actual history download** (NIFTY + BANKNIFTY, monthly chunks):

1. Connect Volrix MCP in Cursor and finish OAuth
2. Export the access token (from Cursor MCP auth store, or a token Volrix gives you):

```bash
export VOLRIX_ACCESS_TOKEN='…'
python -m unittest tests.test_volrix_mcp.TestVolrixFetchJan2025ToToday -v
# or
python -m backtest.fetch_volrix --symbols BANKNIFTY,NIFTY
```

CSVs land in `data/volrix/` (gitignored). Then:

```bash
python -m backtest.analyze --symbol BANKNIFTY --csv data/volrix/banknifty_5m.csv
python -m backtest.analyze --symbol NIFTY --csv data/volrix/nifty_5m.csv
```

If `available_duration` starts after Jan 2025, tests **clip** to the overlap and
still fail if that window is empty.

## 5. Troubleshooting

| Symptom | What to do |
|---------|------------|
| 401 Unauthorized | Re-auth Volrix MCP in Cursor |
| Empty candles | Call `available_duration`; free plans may not include 2025 |
| SSE / proxy errors | Use `https://mcp.volrix.ai/mcp` not `/sse` |
| Cloud Agent has no Volrix tools | OAuth was not completed for this agent; connect in Desktop and re-run, or set `VOLRIX_ACCESS_TOKEN` |

Do not commit tokens or `.env`.
