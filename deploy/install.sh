#!/usr/bin/env bash
# Установка или обновление бота на Ubuntu 22.04/24.04 (от root):
#   bash install.sh
# Повторный запуск обновляет код из репозитория и перезапускает бота; .env не трогает.
set -euo pipefail
REPO="${REPO:-https://github.com/ka5p3/sevenrings-bot.git}"
DIR=/opt/sevenrings-bot

echo "▸ Пакеты"
apt-get -o DPkg::Lock::Timeout=600 update -qq
DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -qq python3 python3-venv python3-pip git curl >/dev/null

echo "▸ Код"
id -u shopbot >/dev/null 2>&1 || useradd --system --home-dir "$DIR" --shell /usr/sbin/nologin shopbot
if [ -d "$DIR/.git" ]; then
  git config --global --add safe.directory "$DIR"
  git -C "$DIR" pull --ff-only
else
  git clone --depth 1 "$REPO" "$DIR"
fi

echo "▸ Зависимости"
python3 -m venv "$DIR/.venv"
"$DIR/.venv/bin/pip" install -q --upgrade pip
"$DIR/.venv/bin/pip" install -q -r "$DIR/requirements.txt"
mkdir -p "$DIR/data"

if [ -n "${BOT_TOKEN:-}" ] && [ -n "${BILLZ_SECRET_TOKEN:-}" ]; then
  echo "▸ Ключи (из секретов GitHub)"
  (cd "$DIR" && .venv/bin/python -m tools.set_secrets --from-env)
elif [ ! -f "$DIR/.env" ]; then
  echo "▸ Ключи"
  (cd "$DIR" && .venv/bin/python -m tools.set_secrets < /dev/tty)
fi
if [ -f "$DIR/deploy/settings.env" ] && [ -f "$DIR/.env" ]; then
  (cd "$DIR" && .venv/bin/python -m tools.set_secrets --apply deploy/settings.env)
fi
chown -R shopbot:shopbot "$DIR"
chmod 600 "$DIR/.env"

echo "▸ Проверка BILLZ"
(cd "$DIR" && sudo -u shopbot BILLZ_CHECK_BRIEF="${BILLZ_CHECK_BRIEF:-0}" .venv/bin/python -m tools.billz_check) || echo "⚠️ BILLZ не ответил — проверьте ключ в $DIR/.env"

WEBAPP_URL="$(grep -E '^WEBAPP_URL=' "$DIR/.env" | tail -n 1 | cut -d= -f2- | tr -d '"'"'"' ' || true)"
WEB_PORT="$(grep -E '^WEB_PORT=' "$DIR/.env" | tail -n 1 | cut -d= -f2- | tr -d '"'"'"' ' || true)"
WEB_HOST="$(printf '%s' "$WEBAPP_URL" | sed -E 's#^https://([^/:]+).*$#\1#')"
if [ -n "$WEBAPP_URL" ] && [ "$WEB_HOST" != "$WEBAPP_URL" ]; then
  echo "▸ HTTPS для мини-приложения: $WEB_HOST"
  if ! command -v caddy >/dev/null 2>&1; then
    if ! DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -qq caddy >/dev/null; then
      # в образе нет universe — ставим из официального репозитория Caddy
      DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -qq gnupg debian-keyring debian-archive-keyring apt-transport-https >/dev/null
      curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/gpg.key | gpg --dearmor --yes -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
      curl -1sLf https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt > /etc/apt/sources.list.d/caddy-stable.list
      apt-get -o DPkg::Lock::Timeout=600 update -qq
      DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -qq caddy >/dev/null
    fi
  fi
  cat > /etc/caddy/Caddyfile <<CADDY
$WEB_HOST {
	encode gzip
	reverse_proxy 127.0.0.1:${WEB_PORT:-8080}
}
CADDY
  if command -v ufw >/dev/null 2>&1 && ufw status | grep -q "Status: active"; then
    ufw allow 80/tcp >/dev/null; ufw allow 443/tcp >/dev/null
  fi
  systemctl enable caddy >/dev/null
  systemctl reload caddy 2>/dev/null || systemctl restart caddy
fi

echo "▸ Автозапуск"
cp "$DIR/deploy/sevenrings-bot.service" /etc/systemd/system/sevenrings-bot.service
systemctl daemon-reload
systemctl enable sevenrings-bot >/dev/null
systemctl restart sevenrings-bot
sleep 6
systemctl --no-pager --lines=0 status sevenrings-bot | head -n 5
journalctl -u sevenrings-bot -n 15 --no-pager
if [ -n "${WEB_HOST:-}" ] && [ "$WEB_HOST" != "${WEBAPP_URL:-}" ]; then
  for _ in $(seq 1 20); do
    curl -fsS --max-time 5 "https://$WEB_HOST/healthz" >/dev/null 2>&1 && break
    sleep 3
  done
  if curl -fsS --max-time 5 "https://$WEB_HOST/healthz"; then
    echo; echo "✓ Мини-приложение: https://$WEB_HOST"
    journalctl -u sevenrings-bot --since "-3min" --no-pager | grep -E "Кнопка|кнопку|ERROR|Traceback" || true
  else
    echo "⚠️ https://$WEB_HOST пока не отвечает — смотрите: journalctl -u caddy -n 30"
    journalctl -u caddy -n 20 --no-pager || true
  fi
fi
echo "✓ Готово. Логи: journalctl -u sevenrings-bot -f"
