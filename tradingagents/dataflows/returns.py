"""Realized-return helpers routed through the configured data vendors.

Used by the memory/reflection loop to grade past trading decisions against
actual price moves. Goes through ``route_to_vendor`` so whichever vendor is
configured (openbb, yfinance, alpha_vantage) supplies the prices, with the
usual fallback chain.
"""

from datetime import datetime, timedelta
from io import StringIO

import pandas as pd

BENCHMARK = "SPY"


def fetch_close_series(symbol: str, start_date: str, end_date: str) -> pd.Series:
    """Fetch a Date-indexed Close series via the configured stock-data vendor.

    Vendors return LLM-oriented strings: `#`-prefixed header lines followed by
    CSV. Raises on missing/unparsable data.
    """
    from .interface import route_to_vendor

    raw = route_to_vendor("get_stock_data", symbol, start_date, end_date)
    df = pd.read_csv(StringIO(raw), comment="#")
    close_col = next((c for c in df.columns if c.strip().lower() == "close"), None)
    date_col = df.columns[0]
    if close_col is None or df.empty:
        raise ValueError(f"No close prices for {symbol} between {start_date} and {end_date}")
    dates = pd.to_datetime(df[date_col], utc=True, errors="coerce").dt.tz_localize(None)
    series = pd.Series(
        pd.to_numeric(df[close_col], errors="coerce").values,
        index=dates,
        name="close",
    ).dropna()
    if series.empty:
        raise ValueError(f"No close prices for {symbol} between {start_date} and {end_date}")
    return series


def fetch_holding_returns(
    ticker: str, trade_date: str, holding_days: int = 5
) -> tuple[float | None, float | None, int | None]:
    """Raw and SPY-alpha return for ticker over holding_days from trade_date.

    Returns (raw_return, alpha_return, actual_holding_days), or
    (None, None, None) when price data is not (yet) available — too recent,
    delisted, or every vendor failed.
    """
    try:
        start = datetime.strptime(trade_date, "%Y-%m-%d")
        end_str = (start + timedelta(days=holding_days + 7)).strftime("%Y-%m-%d")

        stock = fetch_close_series(ticker, trade_date, end_str)
        spy = fetch_close_series(BENCHMARK, trade_date, end_str)

        if len(stock) < 2 or len(spy) < 2:
            return None, None, None

        actual_days = min(holding_days, len(stock) - 1, len(spy) - 1)
        raw = float((stock.iloc[actual_days] - stock.iloc[0]) / stock.iloc[0])
        spy_ret = float((spy.iloc[actual_days] - spy.iloc[0]) / spy.iloc[0])
        return raw, raw - spy_ret, actual_days
    except Exception:
        return None, None, None
