"""Standalone reflection service: grade pending decisions without a full graph.

Resolves pending memory-log entries (decisions whose realized outcome was
unknown at the time) by fetching actual returns through the configured data
vendors and generating LLM reflections. This is the piece the OpenBB
extension exposes as ``obb.tradingagents.reflect`` — OpenBB data grading
TradingAgents' past decisions without running a new analysis.
"""

import logging
from typing import Optional

from tradingagents.agents.utils.memory import TradingMemoryLog
from tradingagents.dataflows.config import set_config
from tradingagents.dataflows.returns import fetch_holding_returns
from tradingagents.default_config import DEFAULT_CONFIG
from tradingagents.llm_clients import create_llm_client

from .reflection import Reflector

logger = logging.getLogger(__name__)


def resolve_pending_outcomes(
    ticker: Optional[str] = None,
    config: Optional[dict] = None,
    holding_days: int = 5,
) -> list[dict]:
    """Resolve pending memory-log entries and return the applied updates.

    Unlike the in-graph variant (which only handles the ticker being run),
    this resolves entries for ALL tickers unless one is given. Entries whose
    price data is not yet available are skipped and retried next call.
    Requires an LLM API key for the reflection text.
    """
    config = {**DEFAULT_CONFIG, **(config or {})}
    set_config(config)

    memory_log = TradingMemoryLog(config)
    pending = memory_log.get_pending_entries()
    if ticker:
        pending = [e for e in pending if e["ticker"] == ticker.upper()]
    if not pending:
        return []

    quick_client = create_llm_client(
        provider=config["llm_provider"],
        model=config["quick_think_llm"],
        base_url=config.get("backend_url"),
    )
    reflector = Reflector(quick_client.get_llm())

    updates = []
    for entry in pending:
        raw, alpha, days = fetch_holding_returns(
            entry["ticker"], entry["date"], holding_days
        )
        if raw is None:
            logger.info(
                "Outcome for %s on %s not available yet; skipping",
                entry["ticker"], entry["date"],
            )
            continue
        reflection = reflector.reflect_on_final_decision(
            final_decision=entry.get("decision", ""),
            raw_return=raw,
            alpha_return=alpha,
        )
        updates.append({
            "ticker": entry["ticker"],
            "trade_date": entry["date"],
            "raw_return": raw,
            "alpha_return": alpha,
            "holding_days": days,
            "reflection": reflection,
        })

    if updates:
        memory_log.batch_update_with_outcomes(updates)
    return updates
