"""Unit tests for the OpenBB data vendor (no network, obb fully mocked)."""

import sys
from unittest.mock import MagicMock, patch

import pandas as pd
import pytest

from tradingagents.dataflows import interface, openbb_vendor
from tradingagents.dataflows.alpha_vantage_common import AlphaVantageRateLimitError
from tradingagents.dataflows.vendor_errors import VendorDataError


def _obbject(df: pd.DataFrame) -> MagicMock:
    result = MagicMock()
    result.to_df.return_value = df
    return result


def _price_df(days: int = 30) -> pd.DataFrame:
    dates = pd.date_range(end="2026-07-07", periods=days, freq="D")
    values = [100.0 + i for i in range(days)]
    return pd.DataFrame(
        {
            "open": values,
            "high": [v + 1 for v in values],
            "low": [v - 1 for v in values],
            "close": values,
            "volume": [1_000_000] * days,
        },
        index=pd.Index(dates, name="date"),
    )


@pytest.fixture()
def mock_obb(monkeypatch):
    obb = MagicMock()
    monkeypatch.setattr(openbb_vendor, "_OBB", obb)
    yield obb
    monkeypatch.setattr(openbb_vendor, "_OBB", None)


@pytest.fixture(autouse=True)
def default_openbb_config(monkeypatch):
    monkeypatch.setattr(openbb_vendor, "get_config", lambda: {"openbb_providers": {}})


@pytest.mark.unit
class TestOpenBBVendor:
    def test_get_stock_data_returns_csv_string(self, mock_obb):
        mock_obb.equity.price.historical.return_value = _obbject(_price_df())

        result = openbb_vendor.get_stock_data("aapl", "2026-06-01", "2026-07-07")

        assert isinstance(result, str)
        assert "# Stock data for AAPL from 2026-06-01 to 2026-07-07" in result
        assert "Close" in result  # columns are title-cased for LLM readability
        mock_obb.equity.price.historical.assert_called_once()
        assert mock_obb.equity.price.historical.call_args.kwargs["provider"] == "yfinance"

    def test_get_stock_data_empty_raises_vendor_error(self, mock_obb):
        mock_obb.equity.price.historical.return_value = _obbject(pd.DataFrame())

        with pytest.raises(VendorDataError):
            openbb_vendor.get_stock_data("AAPL", "2026-06-01", "2026-07-07")

    def test_get_stock_data_provider_exception_wrapped(self, mock_obb):
        mock_obb.equity.price.historical.side_effect = RuntimeError("provider down")

        with pytest.raises(VendorDataError, match="provider down"):
            openbb_vendor.get_stock_data("AAPL", "2026-06-01", "2026-07-07")

    def test_get_indicators_unsupported_raises_value_error(self, mock_obb):
        with pytest.raises(ValueError, match="not supported"):
            openbb_vendor.get_indicators("AAPL", "bogus_indicator", "2026-07-07", 5)

    def test_get_indicators_computes_via_stockstats(self, mock_obb):
        mock_obb.equity.price.historical.return_value = _obbject(_price_df(60))

        result = openbb_vendor.get_indicators("AAPL", "close_10_ema", "2026-07-07", 5)

        assert "## close_10_ema values from 2026-07-02 to 2026-07-07" in result
        assert "2026-07-07:" in result
        assert "10 EMA" in result  # indicator description appended

    def test_financial_statement_freq_mapping(self, mock_obb):
        df = pd.DataFrame({"total_assets": [1, 2]})
        mock_obb.equity.fundamental.balance.return_value = _obbject(df)

        result = openbb_vendor.get_balance_sheet("MSFT", "quarterly")

        assert "# Balance Sheet data for MSFT (quarterly)" in result
        assert mock_obb.equity.fundamental.balance.call_args.kwargs["period"] == "quarter"

        openbb_vendor.get_balance_sheet("MSFT", "annual")
        assert mock_obb.equity.fundamental.balance.call_args.kwargs["period"] == "annual"

    def test_insider_transactions_defaults_to_sec_provider(self, mock_obb):
        df = pd.DataFrame({"filing_date": ["2026-07-01"], "shares": [100]})
        mock_obb.equity.ownership.insider_trading.return_value = _obbject(df)

        result = openbb_vendor.get_insider_transactions("NVDA")

        assert "# Insider Transactions data for NVDA" in result
        call_kwargs = mock_obb.equity.ownership.insider_trading.call_args.kwargs
        assert call_kwargs["provider"] == "sec"

    def test_provider_override_via_config(self, mock_obb, monkeypatch):
        monkeypatch.setattr(
            openbb_vendor,
            "get_config",
            lambda: {"openbb_providers": {"get_balance_sheet": "fmp"}},
        )
        mock_obb.equity.fundamental.balance.return_value = _obbject(
            pd.DataFrame({"a": [1]})
        )

        openbb_vendor.get_balance_sheet("MSFT")

        assert mock_obb.equity.fundamental.balance.call_args.kwargs["provider"] == "fmp"

    def test_get_news_formats_entries(self, mock_obb):
        df = pd.DataFrame(
            {
                "date": ["2026-07-01 09:00:00"],
                "title": ["Apple ships new thing"],
                "text": ["Body text"],
                "url": ["https://example.com/a"],
            }
        )
        mock_obb.news.company.return_value = _obbject(df)

        result = openbb_vendor.get_news("AAPL", "2026-06-30", "2026-07-07")

        assert "### Apple ships new thing" in result
        assert "https://example.com/a" in result

    def test_missing_openbb_raises_vendor_error_with_hint(self, monkeypatch):
        monkeypatch.setattr(openbb_vendor, "_OBB", None)
        monkeypatch.setitem(sys.modules, "openbb", None)

        with pytest.raises(VendorDataError, match="tradingagents\\[openbb\\]"):
            openbb_vendor._get_obb()


@pytest.mark.unit
class TestVendorFallback:
    def test_alpha_vantage_error_is_vendor_data_error(self):
        assert issubclass(AlphaVantageRateLimitError, VendorDataError)

    def test_openbb_registered_for_all_methods(self):
        assert "openbb" in interface.VENDOR_LIST
        for method, vendors in interface.VENDOR_METHODS.items():
            assert "openbb" in vendors, f"openbb missing for {method}"

    def test_route_to_vendor_falls_back_on_vendor_error(self, monkeypatch):
        calls = []

        def failing_openbb(*args, **kwargs):
            calls.append("openbb")
            raise VendorDataError("no data")

        def working_yfinance(*args, **kwargs):
            calls.append("yfinance")
            return "yfinance data"

        monkeypatch.setitem(
            interface.VENDOR_METHODS,
            "get_stock_data",
            {"openbb": failing_openbb, "yfinance": working_yfinance},
        )
        monkeypatch.setattr(
            interface,
            "get_config",
            lambda: {"data_vendors": {"core_stock_apis": "openbb"}, "tool_vendors": {}},
        )

        result = interface.route_to_vendor(
            "get_stock_data", "AAPL", "2026-06-01", "2026-07-07"
        )

        assert result == "yfinance data"
        assert calls == ["openbb", "yfinance"]

    def test_route_to_vendor_raises_when_all_vendors_fail(self, monkeypatch):
        def failing(*args, **kwargs):
            raise VendorDataError("nope")

        monkeypatch.setitem(
            interface.VENDOR_METHODS,
            "get_stock_data",
            {"openbb": failing, "yfinance": failing},
        )
        monkeypatch.setattr(
            interface,
            "get_config",
            lambda: {"data_vendors": {"core_stock_apis": "openbb"}, "tool_vendors": {}},
        )

        with pytest.raises(RuntimeError, match="No available vendor"):
            interface.route_to_vendor(
                "get_stock_data", "AAPL", "2026-06-01", "2026-07-07"
            )
