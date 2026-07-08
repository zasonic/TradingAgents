# Merge Strategy: TradingAgents × OpenBB × Webwright

How three applications merge into one complementary system:

| Layer | Application | Role |
|---|---|---|
| Data & platform | [OpenBB Platform](https://github.com/OpenBB-finance/OpenBB) | 35+ normalized data providers; Python/REST/MCP surfaces |
| Intelligence | TradingAgents (this repo) | Multi-agent LLM analysis and trading decisions |
| Live-web evidence | [Webwright](https://github.com/microsoft/webwright) | Code-as-action browser agent for research beyond the APIs |

```
                 ┌────────────────────────────────────────────┐
                 │            Consumers / front-ends          │
                 │  Python (obb.*)  ·  REST  ·  MCP clients   │
                 └────────────────┬───────────────────────────┘
                                  │ obb.tradingagents.analyze()
                 ┌────────────────▼───────────────────────────┐
   OpenBB  ◄─────┤  TradingAgents graph (analysts → debate →  │
   extension     │  trader → risk → portfolio manager)        │
                 └───────┬───────────────────────┬────────────┘
        data_vendors:    │                       │  research_web tool
        "openbb"         │                       │  (opt-in, subprocess)
                 ┌───────▼────────────┐  ┌───────▼────────────┐
                 │  OpenBB Platform   │  │  Webwright browser │
                 │  yfinance ·  sec · │  │  agent (Playwright)│
                 │  fmp · intrinio …  │  │                    │
                 └────────────────────┘  └────────────────────┘
```

## 1. OpenBB as a TradingAgents data vendor

The `openbb` vendor (`tradingagents/dataflows/openbb_vendor.py`) implements
all nine data methods behind the existing `route_to_vendor` seam. Enable it
per category or per tool:

```python
config = DEFAULT_CONFIG.copy()
config["data_vendors"] = {k: "openbb" for k in config["data_vendors"]}
# Optional: pick OpenBB providers per method (defaults are keyless)
config["openbb_providers"] = {"get_balance_sheet": "fmp"}
```

Install with `pip install "tradingagents[openbb]"`. Defaults use keyless
providers (`yfinance`, `sec`); OpenBB credentials
(`~/.openbb_platform/user_settings.json` or `OPENBB_*` env vars) unlock the
rest — TradingAgents never handles those keys itself.

Vendor failures raise `VendorDataError`
(`tradingagents/dataflows/vendor_errors.py`), which now drives the generic
fallback chain in `dataflows/interface.py`: a missing key, provider outage or
empty result falls through to the next vendor instead of crashing the run.

## 2. TradingAgents as an OpenBB extension

The `openbb-tradingagents` package
(`openbb_platform/extensions/tradingagents/` in the OpenBB repo) registers a
router under the `openbb_core_extension` entry point, so one implementation
is exposed three ways with no extra glue:

- `obb.tradingagents.analyze(symbol="NVDA", date="2026-07-07")` (Python)
- `POST /api/v1/tradingagents/analyze` (REST)
- `tradingagents_analyze` (MCP tool via `openbb-mcp`, usable from Claude,
  Cursor, or any MCP client)

`analyze` runs the full pipeline off the event loop
(`asyncio.to_thread`) and routes TradingAgents' data fetching through OpenBB
(`data_vendors → openbb`), closing the loop: OpenBB feeds the agents, the
agents' decisions surface back through OpenBB. `runs` lists past decisions
from the JSON logs keylessly.

## 3. Webwright bridges (subprocess-only, both directions)

Webwright stays dependency-light: nothing is imported across the boundary in
either direction.

**TradingAgents → Webwright.** Setting `web_research_enabled: True` gives the
social, news and fundamentals analysts a `research_web` tool
(`tradingagents/agents/utils/web_research_tools.py`) that shells out to the
`webwright` CLI with the `dataflows/webwright_config/ta_research.yaml`
overlay (local browser, tight step budget) and returns the agent's findings
plus artifact paths. Requires `webwright` on PATH and its LLM key.

**Webwright → TradingAgents/OpenBB.** The headless CLI mode

```bash
tradingagents analyze --ticker NVDA --date 2026-07-08 --json
```

prints a single JSON decision object, making TradingAgents scriptable by
other agents. Webwright ships a `finance_tools.yaml` overlay (in the
Webwright repo) that advertises this command and the OpenBB REST API to its
browser agent.

## 4. Phase 4: the closed loop

- **Memory grading** (`tradingagents/dataflows/returns.py`,
  `tradingagents/graph/reflection_service.py`): realized raw and SPY-alpha
  returns are fetched through the configured data vendors (OpenBB included,
  with the usual fallback chain) and turned into LLM reflections appended to
  the memory log. Exposed as `obb.tradingagents.reflect` — OpenBB data
  grading TradingAgents' past decisions on demand, for all tickers at once.
- **Background jobs:** `obb.tradingagents.analyze_submit` / `analyze_status`
  / `analyze_result` run the multi-minute analysis off-request; consumers
  (e.g. the DDay Trading desktop app) submit and poll instead of holding an
  HTTP call open.
- **MCP skill:** a `tradingagents` SKILL.md ships in
  `openbb_mcp_server/skills/`, teaching MCP clients tool activation, the
  submit→poll→result flow, and the reflect loop.
- **Workspace copilot:** the extension contributes to `/agents.json`
  route-based discovery (`GET /api/v1/tradingagents/agents.json`, merged by
  the `openbb-api` launcher) and implements a streaming SSE backend at
  `POST /api/v1/tradingagents/v1/query` — ask it to "analyze NVDA on
  2026-07-07" from OpenBB Workspace.
