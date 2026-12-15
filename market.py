"""S&P 500 price history and NYSE session timing."""
import os
from datetime import datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pandas as pd
import yfinance as yf
from pandas.tseries.holiday import (
    AbstractHolidayCalendar, GoodFriday, Holiday, USLaborDay, USMartinLutherKingJr,
    USMemorialDay, USPresidentsDay, USThanksgivingDay, nearest_workday, sunday_to_monday,
)
from pandas.tseries.offsets import CustomBusinessDay

ET = ZoneInfo("America/New_York")
TICKER = "^GSPC"
COLUMNS = ["Open", "High", "Low", "Close", "Volume"]
EXTRAS = {"VIX": "^VIX", "TNX": "^TNX"}  # daily closes of the volatility index and the 10-year Treasury yield
DATA_DIR = Path(os.environ.get("DATA_DIR", Path(__file__).parent / "data"))
SNAPSHOT = Path(__file__).parent / "sp500.csv"  # committed history, so a fresh deploy only needs recent closes
CACHE = DATA_DIR / "sp500.csv"                   # the snapshot plus every close fetched since
MARKET_OPEN = time(9, 30)
SETTLE = timedelta(minutes=15)  # give the closing print a few minutes to settle


class NYSEHolidays(AbstractHolidayCalendar):
    rules = [
        Holiday("New Year's Day", month=1, day=1, observance=sunday_to_monday),
        USMartinLutherKingJr, USPresidentsDay, GoodFriday, USMemorialDay,
        Holiday("Juneteenth", month=6, day=19, start_date="2022-01-01", observance=nearest_workday),
        Holiday("Independence Day", month=7, day=4, observance=nearest_workday),
        USLaborDay, USThanksgivingDay,
        Holiday("Christmas", month=12, day=25, observance=nearest_workday),
    ]


SESSION = CustomBusinessDay(calendar=NYSEHolidays())


def now_et() -> datetime:
    return datetime.now(ET)


def next_session(day) -> pd.Timestamp:
    """First trading day strictly after `day`."""
    return pd.Timestamp(day).normalize() + SESSION


def close_time(day) -> datetime:
    """When a session closes: 4:00 PM ET, or 1:00 PM on the NYSE's half days (July 3 and Christmas Eve when they
    fall Monday to Thursday, and the day after Thanksgiving). Unscheduled closures can't be known ahead."""
    d = pd.Timestamp(day)
    half = ((d.month, d.day) in ((7, 3), (12, 24)) and d.weekday() < 4) or (d.month == 11 and d.weekday() == 4 and 23 <= d.day <= 29)
    return datetime.combine(d.date(), time(13) if half else time(16), ET)


def lock_time(target: pd.Timestamp) -> datetime:
    """Guesses for a session's close lock when that session opens."""
    return datetime.combine(target.date(), MARKET_OPEN, ET)


def _history(ticker: str, start: str) -> pd.DataFrame:
    raw = yf.Ticker(ticker).history(start=start, auto_adjust=False)
    if raw.empty:
        raise ValueError(f"Yahoo returned no data for {ticker}")
    raw.index = raw.index.tz_localize(None).normalize()
    return raw[~raw.index.duplicated(keep="last")]


def _download(start: str) -> pd.DataFrame:
    df = _history(TICKER, start)[COLUMNS].copy()
    for column, ticker in EXTRAS.items():
        df[column] = _history(ticker, start)["Close"]
    return df.round(2)


def load_history(now: datetime) -> pd.DataFrame:
    """Daily OHLCV since 2005, indexed by naive date: the saved history plus whatever Yahoo has added since.
    If Yahoo can't be reached, the saved prices are used as they are."""
    saved = CACHE if CACHE.exists() else SNAPSHOT
    df = pd.read_csv(saved, index_col=0, parse_dates=True) if saved.exists() else None
    if df is not None and not set(EXTRAS) <= set(df.columns):  # a cache from before VIX/TNX were added
        df = pd.read_csv(SNAPSHOT, index_col=0, parse_dates=True)
    # Re-fetch the last week too, in case Yahoo revised a recent close.
    start = "2005-01-01" if df is None else (df.index[-1] - pd.Timedelta(days=7)).strftime("%Y-%m-%d")
    try:
        recent = _download(start)
        df = recent if df is None else pd.concat([df[df.index < recent.index[0]], recent])
    except Exception as e:
        if df is None:
            raise
        print(f"Couldn't reach Yahoo Finance ({e}); using saved prices through {df.index[-1].date()}", flush=True)

    # Yahoo occasionally sends a date twice or a bar with no prices; keep one complete bar per date.
    df = df[~df.index.duplicated(keep="last")].dropna(subset=["High", "Low", "Close"]).sort_index()
    df[list(EXTRAS)] = df[list(EXTRAS)].ffill()  # the bond market closes on some days the stock market doesn't
    # During the session Yahoo's bar for today is a live quote, not a close.
    if df.index[-1].date() == now.date() and now < close_time(now) + SETTLE:
        df = df.iloc[:-1]
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    df.to_csv(CACHE)
    return df
