# Stock Market Guesser

Guess where the S&P 500 will close on the next trading day, then see how the players' guesses stack up
against ten machine-learning models: Linear Regression, Decision Tree, Random Forest, Gradient Boosting,
Naive Bayes, K-Nearest Neighbors, Support Vector Machine, a Neural Network, an Ensemble average, and a
"No Change" baseline.

## Run it locally

```
pip install -r requirements.txt
python app.py
```

Then open http://127.0.0.1:5000. The models train when the server starts, which takes about 10 seconds.

To run the tests (offline; they never touch `data/`):

```
pip install pytest
python -m pytest
```

## How to play

- **Live game.** After each day's close, guess the next trading day's close. Each browser gets one guess,
  and guessing locks when the market opens at 9:30 AM ET. Every guess is saved. **Humanity**'s guess is the
  median of all of them, so a few deliberately terrible guesses can't move it. Your own guess (**You**)
  competes as a separate entrant. The forecasts and the median stay hidden until you lock in. After the
  close, the Live tab shows how Humanity and You did against the bots.
- **Scoreboard.** Each trading day the five closest entrants score 10, 7, 5, 3 and 1 points (ties share the
  better place), and points reset every calendar quarter. There are two leagues:
  - **Humans vs bots:** days at least one person guessed, with You and Humanity competing against the bots.
  - **Bot league:** every trading day the server is running, bots only, so the models keep scoring even when
    nobody plays.

  A head-to-head table shows Humanity's and your win-loss record against each bot.
- **Mystery Day.** Get a random mystery day from the last two years, with 60 days of chart and no date.
  Guess the next close and the answer is revealed right away. Each day's forecasts come from models retrained
  at the start of that month on only the data before it, so they're never more than a month out of date.
  That retraining runs in the background and is saved to `DATA_DIR/backtest.pkl`. Mystery Day takes two or three
  minutes to warm up the first time the server starts. After a restart it's ready within seconds.
- **The models.** A 500-day backtest showing how each model would have done, compared with just guessing
  yesterday's close.

## Self-host on a spare PC (free)

Runs on any always-on Ubuntu Server 24.04 box, with a free public HTTPS URL from Tailscale Funnel. You don't
need a domain or port forwarding, and your home IP stays hidden.

1. Install Ubuntu Server (tick **Install OpenSSH server**), and set the BIOS to power on after a power loss.
2. Install the app as a service:
   ```
   sudo apt update && sudo apt full-upgrade -y && sudo apt install -y git python3-venv unattended-upgrades
   sudo useradd --system --no-create-home --home-dir /opt/stock-guesser --shell /usr/sbin/nologin guesser
   sudo install -d -o guesser -g guesser /opt/stock-guesser
   sudo -u guesser git clone https://github.com/wthacher27/Stock-market-guesser.git /opt/stock-guesser
   sudo -u guesser python3 -m venv /opt/stock-guesser/.venv
   sudo -u guesser /opt/stock-guesser/.venv/bin/pip install -r /opt/stock-guesser/requirements.txt
   sudo cp /opt/stock-guesser/deploy/stock-guesser.service /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now stock-guesser
   ```
   Guesses are saved in `/var/lib/stock-guesser`. To keep the guesses you already have, run
   `sudo systemctl stop stock-guesser`, copy your old `data/game.db` there, run
   `sudo chown guesser:guesser /var/lib/stock-guesser/game.db`, and start the service again.
3. Make it public:
   ```
   curl -fsSL https://tailscale.com/install.sh | sh
   sudo tailscale up                 # open the login link it prints
   sudo tailscale funnel --bg 8000   # follow the link if it asks you to enable Funnel
   sudo ufw allow OpenSSH && sudo ufw enable
   ```
   `tailscale funnel status` prints the public URL (`https://<machine>.<tailnet>.ts.net`). You can rename
   the machine in the Tailscale admin console.

To update: `cd /opt/stock-guesser && sudo -u guesser git pull && sudo -u guesser .venv/bin/pip install -r requirements.txt && sudo systemctl restart stock-guesser`.
Logs: `journalctl -u stock-guesser -f`.

**Backups.** Once a day the app copies `game.db` to `/var/lib/stock-guesser/backups/` and keeps the last 14 copies.
Those copies live on the same disk, so every so often pull one onto another machine, for example from the dev PC:
`scp <user>@<server>:/var/lib/stock-guesser/backups/game-*.db .`

**Dependencies** are pinned to exact versions in `requirements.txt`. If the logs keep saying "Couldn't reach Yahoo
Finance" for days, Yahoo has probably changed its API. Bump `yfinance`, run the tests, push, and update.

## Host it on AWS (Lightsail)

A single Ubuntu VM. Guesses live on its disk, and Caddy handles HTTPS.

1. In the Lightsail console, create an instance: **Linux/Unix → OS Only → Ubuntu 24.04 LTS**, with the **2 GB RAM**
   plan (the models need about 2 GB).
2. **Networking** tab: create a **static IP** and attach it. Under IPv4 firewall, add a rule for **HTTPS (443)**.
   SSH (22) and HTTP (80) are already open, and Caddy needs 80 to get its certificate.
3. Optional: if you have a domain, add an `A` record pointing at the static IP.
4. Click **Connect using SSH** and run:
   ```
   curl -fsSL https://raw.githubusercontent.com/wthacher27/Stock-market-guesser/main/deploy/aws-setup.sh | sudo bash -s -- yourdomain.com
   ```
   Leave off `-- yourdomain.com` to get a free `https://<ip>.sslip.io` URL. The script prints the URL at the end.
   A free DuckDNS name (`name.duckdns.org`, set to the static IP on duckdns.org) works as the domain too. With a domain,
   the old sslip.io URL redirects to it.
5. **Snapshots** tab: turn on **automatic snapshots**. The app's daily backups sit on the same disk, and snapshots
   copy them off it.

6. Point a free uptime monitor (e.g. UptimeRobot) at `https://<your-url>/healthz`. It returns 503 while the app is
   loading, or once a close is more than 3 hours late. That second case usually means Yahoo is blocking the server.

To update, push to GitHub and run the same command again. Logs: `journalctl -u stock-guesser -f`.
To move existing guesses over, see the `game.db` steps in the self-host section above.

## Host it online (Render)

1. Push this repo to GitHub.
2. On render.com, create a **New → Web Service** from the repo.
   - Build command: `pip install -r requirements.txt`
   - Start command: `gunicorn app:app --workers 1 --threads 4 --timeout 300`
3. To keep guesses across restarts and redeploys, add a **Disk** (paid plans), mounted at e.g. `/var/data`,
   and set the environment variable `DATA_DIR=/var/data`. Without a disk the site still works, but saved
   guesses are wiped whenever the server restarts.

Keep `--workers 1`, since each worker would train its own copy of the models.

## Price data

`sp500.csv` is a saved copy of daily S&P 500 prices since 2005, plus the closes of the VIX and the 10-year
Treasury yield (`^TNX`). On each refresh, the server only asks Yahoo
Finance for the last week and appends anything new to `DATA_DIR/sp500.csv`. If Yahoo is unreachable, the app
keeps running on the saved prices, and rounds are scored once Yahoo answers again.

## Files

| File | What it does |
|---|---|
| `market.py` | Loads prices and works out NYSE trading days and lock times. |
| `ml.py` | Builds features (recent returns, moving-average gaps, volatility, RSI, range, volume, overnight gap, VIX, 10-year yield) and trains every model on all saved history (`TRAIN_YEARS` can limit it) to predict tomorrow's % return. Recent days count more: a day's weight halves every `HALF_LIFE_YEARS` (K-Nearest Neighbors can't weigh days, so it weighs them equally). Then each model is calibrated by pulling noisy forecasts toward the typical daily drift. |
| `game.py` | Stores rounds and guesses in SQLite (`DATA_DIR/game.db`), scores them, and makes the daily backup. |
| `app.py` | Flask server. A background thread refreshes prices every 10 minutes and, when a new close arrives, forecasts it and opens the next round. The live models refit once a week (`RETRAIN_DAYS`); in between, each close is forecast with last week's fit. |
| `tune.py` | Offline: picks features, `HALF_LIFE_YEARS` and each model's hyperparameters by walk-forward error on the two years before the backtest. Prints its picks and changes nothing. |
| `tests/` | Offline pytest suite. |
| `static/` | The single-page front end (Chart.js for the price chart). |

Naive Bayes is a classifier, so it sorts days into five return buckets. Its forecast is each bucket's
average return, weighted by how likely the model thinks that bucket is.
