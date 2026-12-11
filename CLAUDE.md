# Stock Market Guesser

A Flask app that runs players' guesses for the next S&P 500 close against a panel of ML models. `README.md` covers gameplay and what each file does.

## Rules that always apply
- Run exactly **one gunicorn worker** and **never use `--preload`**. The models live in process memory, and `app.py:79` starts the background refresher thread at import time, so that thread has to start inside the worker.
- `DATA_DIR` (`market.py:18`) holds `game.db`, which has every guess and the scoreboard. Never delete it or overwrite it. It also holds:
  - `backups/`: daily copies of `game.db`. Keep these.
  - `sp500.csv`: the cached price history.
  - `backtest.pkl`: a saved backtest, safe to delete (it rebuilds in 2–3 minutes).
- To run locally: `python app.py`, then open http://127.0.0.1:5000.
- Run `python -m pytest` before pushing. The tests run offline and never touch `data/`.
- `requirements.txt` pins exact versions. Bump a pin deliberately, re-run the tests, and push. The usual reason is `yfinance` breaking when Yahoo changes its API.

---

## Spare PC server runbook
**This section applies only on the Ubuntu server.** On the Windows dev PC, ignore it. If `grep -q Ubuntu /etc/os-release` fails, you are not on the server.

When the user says "set up the server", work through the steps below in order.
- Every step can be re-run safely. Check whether it's already done, and skip it if so.
- After each step, report one line: done, skipped, or failed (with the error).
- If a step fails, stop and explain. Don't improvise workarounds.

### Target end state
| Item | Value |
|---|---|
| Code | `/opt/stock-guesser`, owned by the system user `guesser`, with a venv at `.venv` |
| Data | `/var/lib/stock-guesser` (`DATA_DIR`). systemd creates it via `StateDirectory` |
| Service | `stock-guesser.service` (from `deploy/`), gunicorn on `127.0.0.1:8000` |
| Public URL | Tailscale Funnel to `localhost:8000`, at `https://<machine>.<tailnet>.ts.net` |
| Firewall | ufw, allowing inbound OpenSSH only |
| Updates | `unattended-upgrades` installs security patches automatically |

### Before Claude starts (the human does this)
1. Flash Ubuntu Server 24.04 LTS to a USB stick with Rufus and install it. Tick **Install OpenSSH server**, and use wired Ethernet if you can.
2. In the BIOS, set **Restore on AC power loss** to **On**.
3. SSH in from the dev PC, then run:
   ```
   sudo apt update && sudo apt install -y git
   curl -fsSL https://claude.ai/install.sh | bash
   git clone https://github.com/wthacher27/Stock-market-guesser.git ~/Stock-market-guesser
   echo "$USER ALL=(ALL) NOPASSWD:ALL" | sudo tee /etc/sudoers.d/90-claude-setup   # temporary; step 9 removes it
   cd ~/Stock-market-guesser && claude
   ```
4. Tell Claude: "set up the server".

### Steps for Claude
1. **Preflight.**
   - `lsb_release -ds` should show Ubuntu 24.04.
   - `sudo -n true` must succeed. If it doesn't, stop and point the user to the sudoers line above.
   - `curl -sI https://pypi.org` must succeed.
   - `free -h` should show at least 1 GB of RAM (the app peaks around 330 MB), and `df -h /` at least 5 GB free.
   - `test -f deploy/stock-guesser.service` must succeed. If it fails, the dev PC hasn't pushed the deploy files yet: stop and say so.
2. **Packages.**
   ```
   sudo apt update && sudo DEBIAN_FRONTEND=noninteractive apt full-upgrade -y
   sudo DEBIAN_FRONTEND=noninteractive apt install -y git python3-venv unattended-upgrades ufw
   ```
   Then add 1 GB of swap, so a memory spike (pip installs, apt upgrades) slows the box down instead of killing the app. Cloud VMs like Lightsail ship with none:
   ```
   test -f /swapfile || { sudo fallocate -l 1G /swapfile && sudo chmod 600 /swapfile && sudo mkswap /swapfile && echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab; }
   swapon --show | grep -q /swapfile || sudo swapon /swapfile
   ```
3. **Service user and code.**
   ```
   id guesser || sudo useradd --system --no-create-home --home-dir /opt/stock-guesser --shell /usr/sbin/nologin guesser
   sudo install -d -o guesser -g guesser /opt/stock-guesser
   test -d /opt/stock-guesser/.git || sudo -u guesser git clone https://github.com/wthacher27/Stock-market-guesser.git /opt/stock-guesser
   test -x /opt/stock-guesser/.venv/bin/python || sudo -u guesser python3 -m venv /opt/stock-guesser/.venv
   sudo -u guesser /opt/stock-guesser/.venv/bin/pip install --no-cache-dir -r /opt/stock-guesser/requirements.txt
   ```
   Always run git in `/opt/stock-guesser` as `sudo -u guesser`. Otherwise git refuses with a "dubious ownership" error.
4. **Service.**
   ```
   sudo cp /opt/stock-guesser/deploy/stock-guesser.service /etc/systemd/system/
   sudo systemctl daemon-reload && sudo systemctl enable --now stock-guesser
   ```
   Then check:
   - `systemctl is-active stock-guesser` reports `active`.
   - `curl -sf --max-time 180 localhost:8000/api/state | head -c 200` returns JSON. The first request waits while the models train.
5. **Optional: bring over existing guesses.** Ask the user whether they want this.
   - If yes, they run this on the **dev PC**: `scp data\game.db <user>@<server>:~/game.db`.
   - Then, on the server:
     ```
     sudo systemctl stop stock-guesser
     sudo install -o guesser -g guesser -m 644 ~/game.db /var/lib/stock-guesser/game.db
     sudo systemctl start stock-guesser
     ```
6. **Tailscale Funnel.**
   1. If `tailscale version` fails, install it: `curl -fsSL https://tailscale.com/install.sh | sh`.
   2. If `tailscale status` says it's logged out, run `sudo tailscale up` **in the background**. It blocks until someone logs in, so show the user the login URL it prints. Then poll `tailscale status` until it shows the machine.
   3. Run `sudo tailscale funnel --bg 8000`. If it prints an admin-console link to enable HTTPS or Funnel, show the user the link, wait for them to confirm, then run it again.
   4. `tailscale funnel status` should list a `https://….ts.net` URL. Give it to the user, and mention they can rename the machine in the Tailscale admin console (for example to `stockguesser`).
7. **Firewall.** Allow SSH **before** enabling ufw, or this session gets locked out:
   `sudo ufw allow OpenSSH && sudo ufw --force enable && sudo ufw status`
8. **Verify.**
   - The service is active, and `journalctl -u stock-guesser --no-pager -n 30` shows "Training models…" and later "Backtest ready…".
   - Ask the user to open the Funnel URL on a phone **with Wi-Fi off**.
   - Ask the user to lock in a guess. Then run `sudo systemctl restart stock-guesser` and confirm the guess survives a page reload.
   - Ask before rebooting, since a reboot ends this session. After the reboot, the user checks that the URL comes back without anyone logging in.
9. **Clean up.** Run `sudo rm /etc/sudoers.d/90-claude-setup`. Tell the user that sudo asks for a password again from now on.

### Later sessions on the server
- **Update:**
  ```
  cd /opt/stock-guesser && sudo -u guesser git pull && sudo -u guesser .venv/bin/pip install --no-cache-dir -r requirements.txt && sudo systemctl restart stock-guesser
  ```
  If `deploy/stock-guesser.service` changed, copy it again and run `daemon-reload` first.
- **Logs:** `journalctl -u stock-guesser -f`. **Public URL:** `tailscale funnel status`.

### Guardrails
- Change code on the dev PC, push it, and pull it here. Never edit files in `/opt/stock-guesser` directly.
- Never bind the app to `0.0.0.0`, open router ports, or add inbound ufw rules. Funnel is the only public entry point.
- Never delete `/var/lib/stock-guesser`, and never change `--workers` or add `--preload`.
- Ask first before rebooting, before changing SSH or network config, and before installing anything not listed here.
