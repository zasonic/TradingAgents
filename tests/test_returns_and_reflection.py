"""Unit tests for vendor-routed returns and the standalone reflection service."""

from unittest.mock import MagicMock, patch

import pytest

from tradingagents.dataflows import returns as returns_mod
from tradingagents.graph import reflection_service


def _csv(symbol_prices: list[tuple[str, float]]) -> str:
    header = "# Stock data (test)\n\n"
    rows = "\n".join(f"{date},{price}" for date, price in symbol_prices)
    return header + "Date,Close\n" + rows + "\n"


PRICES = {
    "NVDA": _csv([("2026-07-01", 100.0), ("2026-07-02", 101.0), ("2026-07-03", 103.0),
                  ("2026-07-06", 104.0), ("2026-07-07", 105.0), ("2026-07-08", 110.0)]),
    "SPY": _csv([("2026-07-01", 500.0), ("2026-07-02", 500.0), ("2026-07-03", 502.5),
                 ("2026-07-06", 505.0), ("2026-07-07", 507.0), ("2026-07-08", 525.0)]),
}


def _fake_route(method, symbol, start, end):
    assert method == "get_stock_data"
    return PRICES[symbol]


@pytest.mark.unit
class TestFetchHoldingReturns:
    def test_computes_raw_and_alpha(self):
        with patch.object(returns_mod, "fetch_close_series", wraps=returns_mod.fetch_close_series), \
             patch("tradingagents.dataflows.interface.route_to_vendor", side_effect=_fake_route):
            raw, alpha, days = returns_mod.fetch_holding_returns("NVDA", "2026-07-01", 5)

        assert days == 5
        assert raw == pytest.approx(0.10)  # 100 -> 110
        assert alpha == pytest.approx(0.10 - 0.05)  # SPY 500 -> 525

    def test_unavailable_data_returns_nones(self):
        with patch(
            "tradingagents.dataflows.interface.route_to_vendor",
            side_effect=RuntimeError("all vendors down"),
        ):
            assert returns_mod.fetch_holding_returns("NVDA", "2026-07-01") == (None, None, None)

    def test_close_series_parses_vendor_string(self):
        with patch("tradingagents.dataflows.interface.route_to_vendor", side_effect=_fake_route):
            series = returns_mod.fetch_close_series("NVDA", "2026-07-01", "2026-07-08")
        assert len(series) == 6
        assert series.iloc[0] == 100.0


@pytest.mark.unit
class TestReflectionService:
    def test_resolves_pending_entries_and_writes_updates(self, tmp_path, monkeypatch):
        config = {
            "memory_log_path": str(tmp_path / "memory.md"),
        }

        fake_memory = MagicMock()
        fake_memory.get_pending_entries.return_value = [
            {"ticker": "NVDA", "date": "2026-07-01", "decision": "BUY"},
            {"ticker": "AAPL", "date": "2026-07-01", "decision": "SELL"},
        ]
        monkeypatch.setattr(reflection_service, "TradingMemoryLog", lambda cfg: fake_memory)

        fake_client = MagicMock()
        monkeypatch.setattr(reflection_service, "create_llm_client", lambda **kw: fake_client)
        fake_reflector = MagicMock()
        fake_reflector.reflect_on_final_decision.return_value = "lesson learned"
        monkeypatch.setattr(reflection_service, "Reflector", lambda llm: fake_reflector)

        monkeypatch.setattr(
            reflection_service,
            "fetch_holding_returns",
            lambda ticker, date, days: (0.1, 0.05, 5) if ticker == "NVDA" else (None, None, None),
        )

        updates = reflection_service.resolve_pending_outcomes(ticker="NVDA", config=config)

        assert len(updates) == 1
        assert updates[0]["ticker"] == "NVDA"
        assert updates[0]["reflection"] == "lesson learned"
        fake_memory.batch_update_with_outcomes.assert_called_once_with(updates)

    def test_no_pending_entries_short_circuits(self, monkeypatch, tmp_path):
        fake_memory = MagicMock()
        fake_memory.get_pending_entries.return_value = []
        monkeypatch.setattr(reflection_service, "TradingMemoryLog", lambda cfg: fake_memory)
        llm_factory = MagicMock()
        monkeypatch.setattr(reflection_service, "create_llm_client", llm_factory)

        assert reflection_service.resolve_pending_outcomes(
            config={"memory_log_path": str(tmp_path / "m.md")}
        ) == []
        llm_factory.assert_not_called()
