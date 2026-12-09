import sqlite3
from datetime import date

import pandas as pd
import pytest

import game


@pytest.fixture(autouse=True)
def fresh_db(monkeypatch, tmp_path):
    monkeypatch.setattr(game, "DB", tmp_path / "game.db")


def test_ties_share_the_better_place():
    assert game.placings({"a": 101, "b": 102, "c": 98, "d": 105}, 100) == {"a": 1, "b": 2, "c": 2, "d": 4}


def test_winners_are_everyone_in_first_place():
    # Misses of 0.004 and 0.001 both round to 0.00, so both bots share 1st, and both win.
    result = game.score_round({"Bot A": 100.004, "Bot B": 99.999, game.YOU: 100.5}, 99.0, 100.0)
    assert result["places"] == {"Bot A": 1, "Bot B": 1, game.YOU: 3}
    assert sorted(result["winners"]) == ["Bot A", "Bot B"]


def test_one_guess_per_player_and_humanity_is_the_median():
    game.open_round("2026-11-02", "2026-11-03", 100.0, {"Bot": 101.0})
    assert game.add_guess("2026-11-02", "p1", 99.0)
    assert not game.add_guess("2026-11-02", "p1", 120.0)
    assert game.add_guess("2026-11-02", "p2", 103.0)
    assert game.add_guess("2026-11-02", "p3", 104.0)
    assert game.player_guess("2026-11-02", "p1") == 99.0
    assert game.crowd("2026-11-02") == (3, 103.0)


def test_scoreboard_points_and_head_to_head():
    game.open_round("2026-11-02", "2026-11-03", 100.0, {"Bot A": 101.0, "Bot B": 104.0})
    game.add_guess("2026-11-02", "me", 102.0)
    game.add_guess("2026-11-02", "someone", 103.0)
    game.resolve(pd.DataFrame({"Close": [100.0, 102.4]}, index=pd.to_datetime(["2026-11-02", "2026-11-03"])))

    # Misses: Humanity (median 102.5) 0.1, You 0.4, Bot A 1.4, Bot B 1.6.
    sb = game.scoreboard("me", "2026 Q4")
    league = sb["leagues"]["2026 Q4"]
    assert {r["entrant"]: r["points"] for r in league["main"]} == {
        game.HUMANITY: 10, game.YOU: 7, "Bot A": 5, "Bot B": 3}
    assert {r["entrant"]: r["points"] for r in league["bots"]} == {"Bot A": 10, "Bot B": 7}
    assert sb["head_to_head"]["all"]["Bot A"][game.YOU] == [1, 0, 0]

    [last] = game.history("me")
    assert last["winners"] == [game.HUMANITY]
    assert last["points"][game.YOU] == 7


def test_backup_keeps_one_copy_a_day(tmp_path):
    game.open_round("2026-11-02", "2026-11-03", 100.0, {"Bot": 101.0})
    folder = tmp_path / "backups"
    folder.mkdir()
    for old in ("2026-01-01", "2026-01-02", "2026-01-03"):
        (folder / f"game-{old}.db").write_bytes(b"")

    game.backup(keep=2)
    game.backup(keep=2)  # a second call the same day does nothing

    today = f"game-{date.today():%Y-%m-%d}.db"
    assert sorted(p.name for p in folder.iterdir()) == ["game-2026-01-03.db", today]
    copy = sqlite3.connect(folder / today)
    try:
        assert copy.execute("SELECT count(*) FROM rounds").fetchone() == (1,)
    finally:
        copy.close()


def test_streak_counts_rounds_in_a_row_and_waits_on_the_open_round():
    for d in ("2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08"):
        game.open_round(d, d, 100.0, {})
    for d in ("2026-01-05", "2026-01-06", "2026-01-07"):
        game.add_guess(d, "p", 100.0)
    game.add_guess("2026-01-05", "q", 100.0)
    assert game.streak("p", latest_open=True) == 3   # hasn't guessed the 8th yet, but it's still open
    assert game.streak("p", latest_open=False) == 0  # the 8th locked without a guess
    assert game.streak("q", latest_open=True) == 0   # skipped the 6th and 7th
    game.add_guess("2026-01-08", "p", 100.0)
    assert game.streak("p", latest_open=False) == 4
