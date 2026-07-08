"""OpenBB Platform data vendor.

Implements the TradingAgents vendor interface on top of the OpenBB Platform
(https://github.com/OpenBB-finance/OpenBB), giving access to 35+ normalized
data providers (yfinance, FMP, Intrinio, SEC, Benzinga, ...) through a single
dependency. Requires the optional extra:

    pip install "tradingagents[openbb]"

Provider selection is per-method via the ``openbb_providers`` config dict
(see ``default_config.py``); defaults use keyless providers (yfinance, sec)
so no API keys are needed out of the box. OpenBB credentials, when needed,
are managed entirely by OpenBB (~/.openbb_platform/user_settings.json or
OPENBB_* environment variables) — TradingAgents never touches them.

Every function returns an LLM-ready string (CSV or markdown) matching the
shapes produced by the yfinance vendor, and raises ``VendorDataError`` on any
provider failure or empty result so ``route_to_vendor`` can fall back to the
next configured vendor.
"""

import functools
from datetime import datetime
from typing import Annotated

from dateutil.relativedelta import relativedelta
import pandas as pd

from .config import get_config
from .vendor_errors import VendorDataError
from .y_finance import SUPPORTED_INDICATORS

_OBB = None

# Keyless defaults; overridable per-method via config["openbb_providers"].
# get_global_news is None because OpenBB world news has no keyless provider —
# the OBB default (keyed) is used, and failures fall back to other vendors.
DEFAULT_PROVIDERS = {
    "get_stock_data": "yfinance",
    "get_indicators": "yfinance",
    "get_fundamentals": "yfinance",
    "get_balance_sheet": "yfinance",
    "get_cashflow": "yfinance",
    "get_income_statement": "yfinance",
    "get_insider_transactions": "sec",
    "get_news": "yfinance",
    "get_global_news": None,
}


def _get_obb():
    global _OBB
    if _OBB is None:
        try:
            from openbb import obb
        except ImportError as e:
            raise VendorDataError(
                "OpenBB Platform is not installed. "
                "Install with: pip install 'tradingagents[openbb]'"
            ) from e
        _OBB = obb
    return _OBB


def _provider_for(method: str) -> str | None:
    configured = get_config().get("openbb_providers", {}) or {}
    return configured.get(method, DEFAULT_PROVIDERS.get(method))


def _provider_kwargs(method: str) -> dict:
    provider = _provider_for(method)
    return {"provider": provider} if provider else {}


def _vendor_errors(func):
    """Convert unexpected provider failures into VendorDataError so the
    vendor fallback chain in route_to_vendor can engage. ValueError (bad
    arguments such as an unsupported indicator or malformed date) propagates
    unchanged — no other vendor would succeed either."""

    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        try:
            return func(*args, **kwargs)
        except (VendorDataError, ValueError):
            raise
        except Exception as e:
            raise VendorDataError(f"OpenBB {func.__name__} failed: {e}") from e

    return wrapper


def _retrieved_on() -> str:
    return f"# Data retrieved on: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} (via OpenBB)\n\n"


def _historical_df(symbol: str, start_date: str, end_date: str, method: str) -> pd.DataFrame:
    obb = _get_obb()
    result = obb.equity.price.historical(
        symbol=symbol.upper(),
        start_date=start_date,
        end_date=end_date,
        **_provider_kwargs(method),
    )
    df = result.to_df()
    if df.empty:
        raise VendorDataError(
            f"OpenBB returned no price data for '{symbol}' between {start_date} and {end_date}"
        )
    return df


@_vendor_errors
def get_stock_data(
    symbol: Annotated[str, "ticker symbol of the company"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
) -> str:
    datetime.strptime(start_date, "%Y-%m-%d")
    datetime.strptime(end_date, "%Y-%m-%d")

    df = _historical_df(symbol, start_date, end_date, "get_stock_data")
    df = df.round({c: 2 for c in ("open", "high", "low", "close") if c in df.columns})
    df.columns = [str(c).title() for c in df.columns]

    header = f"# Stock data for {symbol.upper()} from {start_date} to {end_date}\n"
    header += f"# Total records: {len(df)}\n"
    header += _retrieved_on()
    return header + df.to_csv()


@_vendor_errors
def get_indicators(
    symbol: Annotated[str, "ticker symbol of the company"],
    indicator: Annotated[str, "technical indicator to get the analysis and report of"],
    curr_date: Annotated[str, "The current trading date, YYYY-mm-dd"],
    look_back_days: Annotated[int, "how many days to look back"],
) -> str:
    if indicator not in SUPPORTED_INDICATORS:
        raise ValueError(
            f"Indicator {indicator} is not supported. "
            f"Please choose from: {list(SUPPORTED_INDICATORS.keys())}"
        )
    from stockstats import wrap

    curr_date_dt = datetime.strptime(curr_date, "%Y-%m-%d")
    before = curr_date_dt - relativedelta(days=look_back_days)
    # Fetch a wide window so slow indicators (e.g. 200 SMA) have enough history.
    fetch_start = (before - relativedelta(days=400)).strftime("%Y-%m-%d")

    df = _historical_df(symbol, fetch_start, curr_date, "get_indicators").reset_index()
    sdf = wrap(df)
    sdf[indicator]  # triggers stockstats to compute the column

    # stockstats moves the date column into the index during wrap()
    computed = pd.DataFrame(sdf).reset_index()
    date_col = "date" if "date" in computed.columns else computed.columns[0]
    values = {}
    for _, row in computed.iterrows():
        date_str = pd.Timestamp(row[date_col]).strftime("%Y-%m-%d")
        values[date_str] = "N/A" if pd.isna(row[indicator]) else str(row[indicator])

    ind_string = ""
    cursor = curr_date_dt
    while cursor >= before:
        date_str = cursor.strftime("%Y-%m-%d")
        value = values.get(date_str, "N/A: Not a trading day (weekend or holiday)")
        ind_string += f"{date_str}: {value}\n"
        cursor -= relativedelta(days=1)

    return (
        f"## {indicator} values from {before.strftime('%Y-%m-%d')} to {curr_date}:\n\n"
        + ind_string
        + "\n\n"
        + SUPPORTED_INDICATORS[indicator]
    )


@_vendor_errors
def get_fundamentals(
    ticker: Annotated[str, "ticker symbol of the company"],
    curr_date: Annotated[str, "current date (unused, kept for interface parity)"] = None,
) -> str:
    obb = _get_obb()
    kwargs = _provider_kwargs("get_fundamentals")
    sections = []

    for label, call in (
        ("Company Profile", lambda: obb.equity.profile(symbol=ticker.upper(), **kwargs)),
        ("Key Metrics", lambda: obb.equity.fundamental.metrics(symbol=ticker.upper(), **kwargs)),
    ):
        try:
            df = call().to_df()
        except Exception:
            continue
        if df.empty:
            continue
        row = df.iloc[0]
        lines = [
            f"{str(field).replace('_', ' ').title()}: {value}"
            for field, value in row.items()
            if value is not None and not (isinstance(value, float) and pd.isna(value))
        ]
        sections.append(f"## {label}\n" + "\n".join(lines))

    if not sections:
        raise VendorDataError(f"OpenBB returned no fundamentals data for '{ticker}'")

    header = f"# Company Fundamentals for {ticker.upper()}\n"
    header += _retrieved_on()
    return header + "\n\n".join(sections)


def _financial_statement(method: str, endpoint_name: str, title: str, ticker: str, freq: str) -> str:
    obb = _get_obb()
    endpoint = getattr(obb.equity.fundamental, endpoint_name)
    period = "quarter" if freq.lower().startswith("quarter") else "annual"
    df = endpoint(symbol=ticker.upper(), period=period, **_provider_kwargs(method)).to_df()
    if df.empty:
        raise VendorDataError(f"OpenBB returned no {title.lower()} data for '{ticker}'")

    header = f"# {title} data for {ticker.upper()} ({freq})\n"
    header += _retrieved_on()
    return header + df.to_csv()


@_vendor_errors
def get_balance_sheet(
    ticker: Annotated[str, "ticker symbol of the company"],
    freq: Annotated[str, "frequency of data: 'annual' or 'quarterly'"] = "quarterly",
    curr_date: Annotated[str, "current date in YYYY-MM-DD format"] = None,
) -> str:
    return _financial_statement("get_balance_sheet", "balance", "Balance Sheet", ticker, freq)


@_vendor_errors
def get_cashflow(
    ticker: Annotated[str, "ticker symbol of the company"],
    freq: Annotated[str, "frequency of data: 'annual' or 'quarterly'"] = "quarterly",
    curr_date: Annotated[str, "current date in YYYY-MM-DD format"] = None,
) -> str:
    return _financial_statement("get_cashflow", "cash", "Cash Flow", ticker, freq)


@_vendor_errors
def get_income_statement(
    ticker: Annotated[str, "ticker symbol of the company"],
    freq: Annotated[str, "frequency of data: 'annual' or 'quarterly'"] = "quarterly",
    curr_date: Annotated[str, "current date in YYYY-MM-DD format"] = None,
) -> str:
    return _financial_statement("get_income_statement", "income", "Income Statement", ticker, freq)


@_vendor_errors
def get_insider_transactions(
    ticker: Annotated[str, "ticker symbol of the company"],
) -> str:
    obb = _get_obb()
    df = obb.equity.ownership.insider_trading(
        symbol=ticker.upper(), **_provider_kwargs("get_insider_transactions")
    ).to_df()
    if df.empty:
        raise VendorDataError(f"OpenBB returned no insider transactions for '{ticker}'")

    header = f"# Insider Transactions data for {ticker.upper()}\n"
    header += _retrieved_on()
    return header + df.to_csv()


def _format_news_df(df: pd.DataFrame, limit: int | None = None) -> str:
    date_col = next((c for c in ("date", "published", "created") if c in df.columns), None)
    if date_col is None and df.index.name in ("date", "published"):
        df = df.reset_index()
        date_col = df.columns[0]

    entries = []
    rows = df.head(limit) if limit else df
    for _, row in rows.iterrows():
        title = row.get("title") or "(untitled)"
        date_val = row.get(date_col, "") if date_col else ""
        date_str = str(date_val)[:19]
        body = row.get("text") or row.get("body") or row.get("summary") or ""
        url = row.get("url") or ""
        entry = f"### {title} ({date_str})"
        if body:
            entry += f"\n{str(body)[:1500]}"
        if url:
            entry += f"\nSource: {url}"
        entries.append(entry)
    return "\n\n".join(entries)


@_vendor_errors
def get_news(
    ticker: Annotated[str, "ticker symbol of the company"],
    start_date: Annotated[str, "Start date in yyyy-mm-dd format"],
    end_date: Annotated[str, "End date in yyyy-mm-dd format"],
) -> str:
    obb = _get_obb()
    df = obb.news.company(
        symbol=ticker.upper(),
        start_date=start_date,
        end_date=end_date,
        **_provider_kwargs("get_news"),
    ).to_df()
    if df.empty:
        raise VendorDataError(
            f"OpenBB returned no news for '{ticker}' between {start_date} and {end_date}"
        )
    if df.index.name:
        df = df.reset_index()

    header = f"# News for {ticker.upper()} from {start_date} to {end_date}\n"
    header += _retrieved_on()
    return header + _format_news_df(df)


@_vendor_errors
def get_global_news(
    curr_date: Annotated[str, "current date in yyyy-mm-dd format"],
    look_back_days: Annotated[int, "how many days to look back"] = 7,
    limit: Annotated[int, "maximum number of articles"] = 10,
) -> str:
    obb = _get_obb()
    start = (
        datetime.strptime(curr_date, "%Y-%m-%d") - relativedelta(days=look_back_days)
    ).strftime("%Y-%m-%d")
    df = obb.news.world(
        start_date=start,
        end_date=curr_date,
        limit=limit,
        **_provider_kwargs("get_global_news"),
    ).to_df()
    if df.empty:
        raise VendorDataError(f"OpenBB returned no world news for {start}..{curr_date}")
    if df.index.name:
        df = df.reset_index()

    header = f"# Global news from {start} to {curr_date}\n"
    header += _retrieved_on()
    return header + _format_news_df(df, limit)
