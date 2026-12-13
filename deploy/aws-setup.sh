#!/usr/bin/env bash
# Set up (or update) Stock Market Guesser on an AWS Lightsail/EC2 Ubuntu 24.04 instance. Safe to re-run.
#   sudo bash aws-setup.sh [your-domain.com]
# With no domain it uses <public-ip>.sslip.io, so HTTPS works without buying one. Attach a static IP first.
set -euo pipefail
REPO=https://github.com/wthacher27/Stock-market-guesser.git
APP=/opt/stock-guesser
SSLIP=$(curl -fsS https://checkip.amazonaws.com | tr . -).sslip.io
DOMAIN=${1:-$SSLIP}

# 1 GB of swap: on a 1 GB plan a memory spike (pip, apt) then slows the box instead of killing the app.
test -f /swapfile || { fallocate -l 1G /swapfile && chmod 600 /swapfile && mkswap /swapfile && echo '/swapfile none swap sw 0 0' >> /etc/fstab; }
swapon --show | grep -q /swapfile || swapon /swapfile

apt-get update
DEBIAN_FRONTEND=noninteractive apt-get install -y git python3-venv unattended-upgrades caddy

id guesser &>/dev/null || useradd --system --no-create-home --home-dir $APP --shell /usr/sbin/nologin guesser
install -d -o guesser -g guesser $APP
test -d $APP/.git || sudo -u guesser git clone $REPO $APP
sudo -u guesser git -C $APP pull --ff-only
test -x $APP/.venv/bin/python || sudo -u guesser python3 -m venv $APP/.venv
sudo -u guesser $APP/.venv/bin/pip install --no-cache-dir -q -r $APP/requirements.txt

# gunicorn stays on 127.0.0.1:8000; Caddy is the only public entry and handles HTTPS certificates itself.
cp $APP/deploy/stock-guesser.service /etc/systemd/system/
systemctl daemon-reload
systemctl enable stock-guesser
systemctl restart stock-guesser
printf '%s {\n\tencode gzip\n\treverse_proxy 127.0.0.1:8000\n}\n' "$DOMAIN" > /etc/caddy/Caddyfile
# With a real domain, keep the old sslip.io link working by redirecting it there.
[ "$DOMAIN" = "$SSLIP" ] || printf '%s {\n\tredir https://%s{uri} permanent\n}\n' "$SSLIP" "$DOMAIN" >> /etc/caddy/Caddyfile
systemctl enable caddy
systemctl reload-or-restart caddy

echo "Live at https://$DOMAIN (the first load waits about a minute while the models train)"
