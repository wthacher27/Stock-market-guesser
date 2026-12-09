"""Through the Flask API, offline on the committed price snapshot (see conftest.py)."""
import re
import time
from datetime import datetime, timedelta

import pytest

import app
import game
import market


@pytest.fixture(scope="module")
def snapshot():
    assert app._ready.wait(timeout=180), "the background refresher never loaded"
    return app._snapshot


@pytest.fixture
def client(monkeypatch, snapshot):
    """A fresh browser (new player cookie), an hour before the next session opens."""
    df, _ = snapshot
    before_open = market.lock_time(market.next_session(df.index[-1])) - timedelta(hours=1)
    monkeypatch.setattr(market, "now_et", lambda: before_open)
    return app.app.test_client()


def test_round_opens_without_anyone_visiting(snapshot):
    df, live = snapshot
    rnd = game.get_round(df.index[-1])
    assert rnd is not None and rnd["base_close"] == live.last_close


def test_forecasts_stay_hidden_until_you_guess(client, snapshot):
    _, live = snapshot
    s = client.get("/api/state").get_json()
    assert s["open"] and s["predictions"] is None and s["crowd"]["median"] is None

    assert client.post("/api/guess", json={"guess": live.last_close * 1.5}).status_code == 400
    s = client.post("/api/guess", json={"guess": live.last_close * 1.01}).get_json()
    assert s["guess"] == pytest.approx(live.last_close * 1.01)
    assert set(s["predictions"]) == set(live.forecasts)
    assert s["crowd"]["median"] is not None

    assert client.post("/api/guess", json={"guess": live.last_close}).status_code == 409


def test_practice_hides_the_date_until_you_answer(client):
    deadline = time.time() + 300
    while app._backtest is None:
        assert time.time() < deadline, "the backtest never finished"
        time.sleep(1)

    q = client.get("/api/practice").get_json()
    assert not re.search(r"\d{4}-\d{2}-\d{2}", q["q"])

    # A rejected guess doesn't use up the question.
    assert client.post("/api/practice", json={"q": q["q"], "guess": q["base_close"] * 2}).status_code == 400
    answer = client.post("/api/practice", json={"q": q["q"], "guess": q["base_close"]})
    assert answer.status_code == 200
    result = answer.get_json()["result"]
    assert result["base"] == pytest.approx(q["base_close"])
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}", result["base_date"])
    assert result["places"][game.YOU] >= 1

    assert client.post("/api/practice", json={"q": q["q"], "guess": q["base_close"]}).status_code == 410
    assert client.post("/api/practice", json=["not", "an", "object"]).status_code == 410


def test_one_network_gets_a_few_guesses_per_round(client, snapshot):
    _, live = snapshot
    neighbor = {"REMOTE_ADDR": "203.0.113.7"}
    for _ in range(app.GUESSES_PER_IP):
        fresh = app.app.test_client()  # a new browser on the same network
        assert fresh.post("/api/guess", json={"guess": live.last_close}, environ_base=neighbor).status_code == 200
    blocked = app.app.test_client().post("/api/guess", json={"guess": live.last_close}, environ_base=neighbor)
    assert blocked.status_code == 429
    elsewhere = app.app.test_client().post("/api/guess", json={"guess": live.last_close},
                                           environ_base={"REMOTE_ADDR": "198.51.100.2"})
    assert elsewhere.status_code == 200


def test_healthz_fails_once_a_close_is_late(monkeypatch, snapshot):
    df, _ = snapshot
    due = datetime.combine(market.next_session(df.index[-1]).date(), market.CLOSE_FINAL, market.ET)
    monkeypatch.setattr(market, "now_et", lambda: due)
    assert app.app.test_client().get("/healthz").status_code == 200
    monkeypatch.setattr(market, "now_et", lambda: due + app.STALE_AFTER)
    assert app.app.test_client().get("/healthz").status_code == 503
