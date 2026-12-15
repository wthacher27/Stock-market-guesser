"""Stock Market Guesser: everyone's guesses vs a panel of ML models on the next S&P 500 close."""
import ipaddress
import json
import random
import secrets
import threading
import time
import traceback
import warnings
from collections import Counter, OrderedDict
from datetime import timedelta

from flask import Flask, abort, g, jsonify, make_response, request
from werkzeug.middleware.proxy_fix import ProxyFix

import game
import market
import ml

warnings.filterwarnings("ignore", module="yfinance")

app = Flask(__name__, static_folder="static", static_url_path="")
# Behind Caddy/Funnel, trust the proxy's X-Forwarded-For/Proto so remote_addr is the visitor and is_secure is
# true on HTTPS. Safe because gunicorn only listens on 127.0.0.1, so only the proxy can reach it.
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=0)
REFRESH_SECONDS = 600
PRACTICE_HISTORY = 60
PRACTICE_OPEN = 10_000  # unanswered practice questions remembered at once
COOKIE = "player"
GUESSES_PER_IP = 5          # per round: room for a household or office sharing one address
STALE_AFTER = timedelta(hours=3)  # /healthz fails once a close is this late
_snapshot = None             # (price history, live models), replaced whole by the refresher
_backtest = None             # ml.Backtest, None until the first run finishes
_ready = threading.Event()   # set once the first snapshot is in
_backtester = ml.Backtester(market.DATA_DIR / "backtest.pkl")
_practice = OrderedDict()    # practice question id -> its date, so the date isn't in the question
# ponytail: in memory, so a restart resets the counts. Move to SQLite if people abuse restarts.
_ip_guesses = (None, Counter())  # (round, guesses per IP this round)

WARMING_UP = ("Mystery days are warming up: the models are being retrained month by month through the last two years. "
              "The first time the server starts, this takes two or three minutes.")
LOADING = "Still loading market data and training the models. Try again in a minute."
EXPIRED = "That mystery day has expired."


def refresh():
    """Fetch prices. On a new close, retrain and open the next round. Then score finished rounds and back up
    the database. Opening rounds here rather than on a visit means the bot league scores every trading day."""
    global _snapshot, _backtest
    df = market.load_history(market.now_et())
    base = df.index[-1]
    live = _snapshot[1] if _snapshot else None
    if live is None or live.as_of != base:
        live = ml.train_live(df, live)  # refits weekly, otherwise reuses last week's models
    game.open_round(base, market.next_session(base), live.last_close, live.forecasts)
    game.resolve(df)
    game.backup()
    _snapshot = (df, live)
    _ready.set()
    # The first run retrains month by month through two years (a minute or two), unless a saved one is
    # reused; later runs only redo the current month.
    if _backtest is None or _backtest.as_of != base:
        _backtest = _backtester.run(df)
        print(f"Backtest ready through {base.date()}", flush=True)


def refresher():
    """Refresh every 10 minutes. A failure is logged and the last good data keeps being served."""
    while True:
        try:
            refresh()
        except Exception:
            traceback.print_exc()
        time.sleep(REFRESH_SECONDS)


# Starts at import, so under gunicorn it runs inside the worker. That's why there's no --preload.
threading.Thread(target=refresher, daemon=True).start()


def current():
    """The latest (price history, live models). Right after startup, waits for the first load."""
    if not _ready.wait(timeout=120):
        abort(make_response(jsonify(error=LOADING), 503))
    return _snapshot


@app.before_request
def identify():
    """Each browser gets an anonymous id so it can guess once per round."""
    g.player = request.cookies.get(COOKIE) or secrets.token_urlsafe(16)


@app.after_request
def remember(response):
    if request.cookies.get(COOKIE) != g.player:
        response.set_cookie(COOKIE, g.player, max_age=2 * 365 * 86400, httponly=True, samesite="Lax",
                            secure=request.is_secure)
    return response


def day(ts) -> str:
    return ts.strftime("%Y-%m-%d")


def series(closes) -> list:
    return [{"date": day(d), "close": round(float(c), 2)} for d, c in closes.items()]


def parse_guess(reference: float):
    """The posted guess as a float, or an error message."""
    try:
        value = float((request.get_json(silent=True) or {})["guess"])
    except (KeyError, TypeError, ValueError):
        return None, "Enter a price."
    if not 0.8 * reference < value < 1.2 * reference:
        return None, "That's more than 20% away from the last close. Try something realistic."
    return value, None


@app.get("/")
def index():
    return app.send_static_file("index.html")


@app.get("/healthz")
def healthz():
    """For an uptime monitor: 503 while loading, or when the latest close is late (Yahoo is failing)."""
    if not _ready.is_set():
        return jsonify(ok=False, error="loading"), 503
    base = _snapshot[0].index[-1]
    due = market.close_time(market.next_session(base)) + market.SETTLE + STALE_AFTER
    ok = market.now_et() < due
    return jsonify(ok=ok, as_of=day(base)), 200 if ok else 503


@app.get("/api/state")
def state():
    df, live = current()
    base = df.index[-1]
    target = market.next_session(base)
    lock = market.lock_time(target)
    is_open = market.now_et() < lock
    rnd = game.get_round(base)
    guess = game.player_guess(base, g.player)
    count, median = game.crowd(base)
    # Forecasts and the crowd's pick stay hidden until you commit, so they can't anchor your guess.
    reveal = guess is not None or not is_open
    bt = _backtest
    return jsonify({
        "as_of": day(base),
        "last_close": live.last_close,
        "prev_close": float(df["Close"].iloc[-2]),
        "target_date": day(target),
        "lock_at": lock.isoformat(),
        "close_at": market.close_time(target).isoformat(),
        "open": is_open,
        "guess": guess,
        "streak": game.streak(g.player, is_open),
        "crowd": {"count": count, "median": median if reveal else None},
        "predictions": json.loads(rnd["predictions"]) if reveal else None,
        "history": series(df["Close"].iloc[-120:]),
        "rounds": game.history(g.player),
        "accuracy": game.accuracy(g.player),
        "scoreboard": game.scoreboard(g.player, game.quarter(market.now_et().date())),
        "models": [{"model": m, "about": about} for m, about in ml.ABOUT.items()],
        "backtest": None if bt is None else {
            "days": len(bt.table), "start": day(bt.table.index[0]), "end": day(bt.table.index[-1]),
            "train_years": ml.TRAIN_YEARS, "models": bt.metrics},
    })


@app.post("/api/guess")
def guess():
    df, live = current()
    base = df.index[-1]
    target = market.next_session(base)
    if market.now_et() >= market.lock_time(target):
        return jsonify(error="Guessing is closed: that session has already opened."), 409
    value, error = parse_guess(live.last_close)
    if error:
        return jsonify(error=error), 400
    global _ip_guesses
    if _ip_guesses[0] != base:
        _ip_guesses = (base, Counter())
    counts = _ip_guesses[1]
    # Loopback means no proxy told us the visitor's address (local dev), so there's nothing to count.
    ip = request.remote_addr or "127.0.0.1"
    counted = not ipaddress.ip_address(ip).is_loopback
    if counted and counts[ip] >= GUESSES_PER_IP:
        return jsonify(error="Too many guesses from your network this round. Try again after the next close."), 429
    if not game.add_guess(base, g.player, value):
        return jsonify(error="You already locked in a guess for this session."), 409
    if counted:
        counts[ip] += 1
    return state()


@app.get("/api/practice")
def practice_question():
    """A random day from the last two years, forecast by models trained only on data from before its month.
    The question carries an opaque id, so its date stays hidden until you answer."""
    df, _ = current()
    bt = _backtest
    if bt is None:
        return jsonify(error=WARMING_UP), 503
    when = random.choice(bt.table.index)
    qid = secrets.token_urlsafe(8)
    _practice[qid] = when
    while len(_practice) > PRACTICE_OPEN:
        _practice.popitem(last=False)
    return jsonify({"q": qid, "base_close": float(bt.table.at[when, "base"]),
                    "history": [p["close"] for p in series(df["Close"].loc[:when].iloc[-PRACTICE_HISTORY:])]})


@app.post("/api/practice")
def practice_answer():
    df, _ = current()
    bt = _backtest
    if bt is None:
        return jsonify(error=WARMING_UP), 503
    try:
        qid = (request.get_json(silent=True) or {})["q"]
        row = bt.table.loc[_practice[qid]]
    except (KeyError, TypeError):
        # Unknown id: already answered, forgotten in a restart, or the day left the two-year window.
        return jsonify(error=EXPIRED), 410
    value, error = parse_guess(float(row["base"]))
    if error:
        return jsonify(error=error), 400
    _practice.pop(qid, None)
    forecasts = {m: float(row[m]) for m in row.index if m not in ("base", "actual", "target")}
    result = game.score_round({game.YOU: value, **forecasts}, float(row["base"]), float(row["actual"]))
    return jsonify({
        "result": {"base_date": day(row.name), "target_date": day(row["target"]), "base": float(row["base"]),
                   "actual": float(row["actual"]), **result},
        "history": series(df["Close"].loc[:row["target"]].iloc[-PRACTICE_HISTORY - 1:]),
    })


if __name__ == "__main__":
    print("Open http://127.0.0.1:5000 (models are training; the first load may take a few seconds)", flush=True)
    app.run(port=5000, threaded=True)
