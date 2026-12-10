#!/usr/bin/env bash
# One-time setup of the bot on a fresh Ubuntu 24.04 server (see DEPLOY.md).
#
#   curl -fsSL https://raw.githubusercontent.com/LittleChromy/day-trading-bot/BRANCH/deploy/setup-server.sh | sudo bash
#
# Safe to run again: it keeps an existing .env and database and just updates and restarts.
set -euo pipefail

REPO="${REPO:-https://github.com/LittleChromy/day-trading-bot.git}"
BRANCH="${BRANCH:-claude/wonderful-keller-q7vjna}"
APP_DIR="${APP_DIR:-/opt/day-trading-bot}"

say() { printf '\n\033[1;36m==> %s\033[0m\n' "$*"; }
fail() { printf '\n\033[1;31mERROR: %s\033[0m\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "Run this as root (put sudo in front)."
# Questions are read from the keyboard (/dev/tty), not stdin: when this script is
# piped from curl, stdin is the script itself.
[ -r /dev/tty ] || fail "Run this in an interactive terminal."
ask() { read -r "$@" < /dev/tty; }

# --------------------------------------------------------------- system
say "Updating the system (a few minutes)"
export DEBIAN_FRONTEND=noninteractive
apt-get update -q
apt-get upgrade -yq
apt-get install -yq git curl ca-certificates ufw unattended-upgrades nano python3 fail2ban
systemctl enable --now fail2ban  # blocks addresses that keep guessing the server's SSH password
dpkg-reconfigure -f noninteractive unattended-upgrades  # install security fixes automatically

if ! command -v docker >/dev/null 2>&1; then
  say "Installing Docker"
  curl -fsSL https://get.docker.com | sh
fi
systemctl enable --now docker

# Building the dashboard needs more memory than the smallest servers have
if [ "$(swapon --show --noheadings | wc -l)" -eq 0 ] && [ "$(awk '/MemTotal/ {print $2}' /proc/meminfo)" -lt 3000000 ]; then
  say "Adding 2 GB of swap memory"
  fallocate -l 2G /swapfile
  chmod 600 /swapfile
  mkswap /swapfile >/dev/null
  swapon /swapfile
  grep -q '^/swapfile' /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab
fi

say "Turning on the firewall (only SSH and the website are reachable)"
ufw allow OpenSSH >/dev/null
ufw allow 80/tcp >/dev/null
ufw allow 443/tcp >/dev/null
ufw allow 443/udp >/dev/null
ufw --force enable >/dev/null

# ----------------------------------------------------------------- code
if [ -d "$APP_DIR/.git" ]; then
  say "Updating the bot's code"
  git -C "$APP_DIR" fetch -q origin "$BRANCH"
  git -C "$APP_DIR" checkout -q "$BRANCH"
  git -C "$APP_DIR" pull -q --ff-only origin "$BRANCH"
else
  say "Downloading the bot"
  git clone -q --branch "$BRANCH" "$REPO" "$APP_DIR"
fi
cd "$APP_DIR"

# ------------------------------------------------------------- settings
set_env() {  # set_env KEY VALUE  (values may contain any characters)
  python3 - "$1" "$2" <<'PY'
import sys
key, value = sys.argv[1], sys.argv[2]
lines = open('.env').read().splitlines()
out, done = [], False
for line in lines:
    if line.startswith(key + '='):
        if not done:
            out.append(f'{key}={value}')
            done = True
        continue
    out.append(line)
if not done:
    out.append(f'{key}={value}')
open('.env', 'w').write('\n'.join(out) + '\n')
PY
}

if [ -f .env ]; then
  say "Keeping your existing settings (.env). Change them later with: tradingbot settings"
else
  say "A few questions to set up your bot"
  domain='' alpaca_key='' alpaca_secret='' admin_user='' admin_pass='' admin_pass2='' sec_email='' discord='' auto=''
  cp .env.example .env
  chmod 600 .env

  public_ip="$(curl -fsS4 --max-time 10 https://api.ipify.org || hostname -I | awk '{print $1}')"
  echo
  echo "Web address: if you bought a domain (e.g. kingarthurstradingbot.com) and pointed it at"
  echo "this server ($public_ip), type it. Otherwise press Enter to use a free temporary address."
  ask -p "Domain: " domain
  domain="${domain#http://}"; domain="${domain#https://}"; domain="${domain%%/*}"
  if [ -z "$domain" ]; then
    domain="${public_ip//./-}.sslip.io"
    echo "Using $domain"
  fi
  set_env DOMAIN "$domain"

  echo
  ask -p "Alpaca API key (paper, starts with PK): " alpaca_key
  ask -sp "Alpaca secret key (hidden as you type): " alpaca_secret; echo
  set_env ALPACA_API_KEY "$alpaca_key"
  set_env ALPACA_SECRET_KEY "$alpaca_secret"

  echo
  ask -p "Admin username [admin]: " admin_user
  while true; do
    ask -sp "Admin password (8+ characters, hidden): " admin_pass; echo
    ask -sp "Repeat it: " admin_pass2; echo
    [ "$admin_pass" = "$admin_pass2" ] && [ "${#admin_pass}" -ge 8 ] && break
    echo "Passwords didn't match or were shorter than 8 characters. Try again."
  done
  set_env ADMIN_USERNAME "${admin_user:-admin}"
  set_env ADMIN_PASSWORD "$admin_pass"

  echo
  ask -p "Your email, for SEC insider data (Enter to skip): " sec_email
  [ -n "$sec_email" ] && set_env SEC_USER_AGENT "DayTradingBot $sec_email"
  ask -p "Discord webhook link (Enter to skip): " discord
  [ -n "$discord" ] && set_env DISCORD_WEBHOOK_URL "$discord"

  ask -p "Start your admin account with auto-trading ON? (simulated money) [y/N]: " auto
  [[ "${auto,,}" == y* ]] && set_env AUTO_TRADE true

  # Server-only secrets, generated here and never shown
  set_env POSTGRES_PASSWORD "$(python3 -c 'import secrets; print(secrets.token_hex(24))')"
  set_env SECRET_KEY "$(python3 -c 'import secrets; print(secrets.token_hex(32))')"
  set_env FLASK_ENV production
fi

grep -q '^DOMAIN=.\+' .env || fail "DOMAIN is missing from $APP_DIR/.env"

# ---------------------------------------------------------------- tools
install -m 755 deploy/tradingbot.sh /usr/local/bin/tradingbot
cat > /etc/cron.d/tradingbot-backup <<'CRON'
# Daily database backup at 02:30 server time (keeps the 14 newest)
30 2 * * * root /usr/local/bin/tradingbot backup >> /var/log/tradingbot-backup.log 2>&1
CRON

# ---------------------------------------------------------------- start
say "Building and starting the bot (5-15 minutes the first time)"
docker compose -f docker-compose.yml -f docker-compose.server.yml up -d --build

say "Waiting for the bot to come up"
for _ in $(seq 1 60); do
  if curl -fs http://127.0.0.1:3000/api/health/status >/dev/null 2>&1; then break; fi
  sleep 5
done
curl -fs http://127.0.0.1:3000/api/health/status >/dev/null 2>&1 \
  || fail "The bot did not start. See what went wrong with: tradingbot logs"

domain="$(grep -E '^DOMAIN=' .env | tail -n 1 | cut -d= -f2-)"
say "Done! Your bot is at:  https://$domain"
echo "  (the padlock certificate can take a minute or two on the first visit)"
echo
echo "Useful commands:  tradingbot status | tradingbot logs | tradingbot update | tradingbot settings"
