#!/usr/bin/env bash
# Day-to-day control of the bot on a cloud server. Installed as /usr/local/bin/tradingbot.
set -euo pipefail

APP_DIR="${APP_DIR:-/opt/day-trading-bot}"
cd "$APP_DIR"
compose() { docker compose -f docker-compose.yml -f docker-compose.server.yml "$@"; }
env_value() { grep -E "^$1=" .env | tail -n 1 | cut -d= -f2-; }

usage() {
  cat <<'USAGE'
tradingbot <command>

  status            is everything running?
  url               the dashboard address
  logs [service]    follow the logs (backend by default; Ctrl+C to stop)
  restart           restart everything (after editing settings)
  settings          edit the settings file, then restart the backend
  update            download the newest version of the bot and rebuild
  backup            save a copy of the database now
  restore FILE      replace the database with a backup (.sql)
  stop | start      stop or start the bot
USAGE
}

backup() {
  mkdir -p backups
  local file
  file="backups/backup-$(date +%Y%m%d-%H%M%S).sql"
  compose exec -T postgres pg_dump -U trading_user -d day_trading_bot --no-owner --no-privileges > "$file"
  gzip -f "$file"
  # keep the 14 newest
  find backups -name 'backup-*.sql.gz' -printf '%T@ %p\n' | sort -rn | tail -n +15 | cut -d' ' -f2- | xargs -r rm -f
  echo "Saved $APP_DIR/$file.gz"
}

case "${1:-}" in
  status) compose ps ;;
  url) echo "https://$(env_value DOMAIN)" ;;
  logs) compose logs -f --tail 100 "${2:-backend}" ;;
  restart) compose up -d && compose restart backend frontend caddy ;;
  settings)
    "${EDITOR:-nano}" .env
    compose up -d --force-recreate backend caddy
    echo "Settings applied."
    ;;
  update)
    git pull --ff-only
    compose up -d --build
    docker image prune -f >/dev/null
    echo "Updated to: $(git log -1 --format='%h %s')"
    ;;
  backup) backup ;;
  restore)
    file="${2:?Usage: tradingbot restore FILE.sql}"
    [ -f "$file" ] || { echo "No such file: $file"; exit 1; }
    read -rp "This replaces ALL accounts and trades on this server with $file. Type RESTORE to continue: " answer
    [ "$answer" = "RESTORE" ] || { echo "Cancelled."; exit 1; }
    backup
    compose stop backend
    compose exec -T postgres psql -U trading_user -d day_trading_bot -v ON_ERROR_STOP=1 \
      -c 'DROP SCHEMA public CASCADE; CREATE SCHEMA public;' >/dev/null 2>&1
    if [[ "$file" == *.gz ]]; then gunzip -c "$file"; else cat "$file"; fi \
      | compose exec -T postgres psql -U trading_user -d day_trading_bot -v ON_ERROR_STOP=1 -q >/dev/null
    compose start backend
    echo "Restored. Log in with the accounts from the backup."
    ;;
  stop) compose stop ;;
  start) compose up -d ;;
  *) usage ;;
esac
