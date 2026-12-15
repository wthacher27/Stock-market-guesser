from datetime import datetime

import pandas as pd
import pytest

import market


@pytest.mark.parametrize("day, after", [
    ("2026-10-30", "2026-11-02"),  # weekend
    ("2026-04-02", "2026-04-06"),  # Good Friday
    ("2026-06-18", "2026-06-22"),  # Juneteenth, a Friday
    ("2026-07-02", "2026-07-06"),  # July 4 is a Saturday, so the market closes Friday the 3rd
    ("2026-11-25", "2026-11-27"),  # Thanksgiving
])
def test_next_session_skips_weekends_and_holidays(day, after):
    assert market.next_session(day) == pd.Timestamp(after)


def test_guessing_locks_at_the_open():
    lock = market.lock_time(pd.Timestamp("2026-11-13"))
    assert (lock.date().isoformat(), lock.hour, lock.minute, lock.tzinfo) == ("2026-11-13", 9, 30, market.ET)


def bars(*rows):
    """Daily OHLCV like Yahoo returns, from (date, close) pairs."""
    closes = [c for _, c in rows]
    return pd.DataFrame({"Open": closes, "High": closes, "Low": closes, "Close": closes, "Volume": 1e9,
                         "VIX": 20.0, "TNX": 4.0}, index=pd.DatetimeIndex([d for d, _ in rows]))


def test_load_history_cleans_yahoo_rows(monkeypatch, tmp_path):
    bars(("2026-11-02", 100.0), ("2026-11-03", 101.0)).to_csv(tmp_path / "snapshot.csv")
    monkeypatch.setattr(market, "SNAPSHOT", tmp_path / "snapshot.csv")
    monkeypatch.setattr(market, "CACHE", tmp_path / "cache.csv")
    monkeypatch.setattr(market, "DATA_DIR", tmp_path)
    yahoo = bars(("2026-11-03", 101.5), ("2026-11-04", 102.0), ("2026-11-04", 102.5),
                 ("2026-11-05", float("nan")), ("2026-11-06", 103.0))
    monkeypatch.setattr(market, "_download", lambda start: yahoo)

    # Midday on the 6th: that bar is a live quote, not a close.
    df = market.load_history(datetime(2026, 11, 6, 12, 0, tzinfo=market.ET))
    assert list(df.index.strftime("%Y-%m-%d")) == ["2026-11-02", "2026-11-03", "2026-11-04"]
    assert df.loc["2026-11-03", "Close"] == 101.5  # Yahoo's revision replaces the saved close
    assert df.loc["2026-11-04", "Close"] == 102.5  # of two bars for one date, the later wins
    assert (tmp_path / "cache.csv").exists()

    # After the close settles, the 6th counts.
    df = market.load_history(datetime(2026, 11, 6, 16, 30, tzinfo=market.ET))
    assert df.index[-1] == pd.Timestamp("2026-11-06")


def test_a_cache_from_before_vix_is_rebuilt_from_the_snapshot(monkeypatch, tmp_path):
    bars(("2026-11-02", 100.0)).to_csv(tmp_path / "snapshot.csv")
    bars(("2026-11-02", 100.0)).drop(columns=list(market.EXTRAS)).to_csv(tmp_path / "cache.csv")
    monkeypatch.setattr(market, "SNAPSHOT", tmp_path / "snapshot.csv")
    monkeypatch.setattr(market, "CACHE", tmp_path / "cache.csv")
    monkeypatch.setattr(market, "DATA_DIR", tmp_path)
    monkeypatch.setattr(market, "_download", lambda start: (_ for _ in ()).throw(ConnectionError()))
    df = market.load_history(datetime(2026, 11, 6, 17, 0, tzinfo=market.ET))
    assert df.loc["2026-11-02", "VIX"] == 20.0


@pytest.mark.parametrize("day, hour", [
    ("2026-11-13", 16),  # an ordinary Friday
    ("2026-11-27", 13),  # the day after Thanksgiving
    ("2026-12-24", 13),  # Christmas Eve, a Thursday
    ("2027-12-23", 16),  # Christmas falls on a Saturday, so the 24th is the holiday and the 23rd is a full day
    ("2025-07-03", 13),  # July 3, a Thursday
    ("2026-07-02", 16),  # July 4 is a Saturday, so the 3rd is the holiday and the 2nd is a full day
])
def test_close_time_knows_half_days(day, hour):
    close = market.close_time(day)
    assert (close.hour, close.minute, close.tzinfo) == (hour, 0, market.ET)


def test_a_half_day_close_counts_once_it_settles(monkeypatch, tmp_path):
    bars(("2026-11-25", 100.0)).to_csv(tmp_path / "snapshot.csv")
    monkeypatch.setattr(market, "SNAPSHOT", tmp_path / "snapshot.csv")
    monkeypatch.setattr(market, "CACHE", tmp_path / "cache.csv")
    monkeypatch.setattr(market, "DATA_DIR", tmp_path)
    monkeypatch.setattr(market, "_download", lambda start: bars(("2026-11-25", 100.0), ("2026-11-27", 101.0)))
    df = market.load_history(datetime(2026, 11, 27, 13, 20, tzinfo=market.ET))
    assert df.index[-1] == pd.Timestamp("2026-11-27")
