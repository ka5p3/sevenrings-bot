#!/usr/bin/env bash
# Установка или обновление бота на Ubuntu 22.04/24.04 (от root):
#   bash install.sh
# Повторный запуск обновляет код из репозитория и перезапускает бота; .env не трогает.
set -euo pipefail
REPO="${REPO:-https://github.com/ka5p3/sevenrings-bot.git}"
DIR=/opt/sevenrings-bot

echo "▸ Пакеты"
apt-get -o DPkg::Lock::Timeout=600 update -qq
DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=600 install -y -qq python3 python3-venv python3-pip git >/dev/null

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

echo "▸ Автозапуск"
cp "$DIR/deploy/sevenrings-bot.service" /etc/systemd/system/sevenrings-bot.service
systemctl daemon-reload
systemctl enable sevenrings-bot >/dev/null
systemctl restart sevenrings-bot
sleep 6
systemctl --no-pager --lines=0 status sevenrings-bot | head -n 5
journalctl -u sevenrings-bot -n 15 --no-pager
echo "✓ Готово. Логи: journalctl -u sevenrings-bot -f"
