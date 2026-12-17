#!/usr/bin/env bash
# Безопасно прописывает Telegram-бота согласования в /opt/anu-ai/.env.
# Токен вводится скрыто и не попадает в history/ps.
#
#   sudo bash infra/scripts/set-telegram-env.sh
#
# После запуска: sudo docker compose --profile bot up -d
set -euo pipefail

ENV_FILE="${ENV_FILE:-/opt/anu-ai/.env}"
[[ -f "$ENV_FILE" ]] || { echo "Нет файла $ENV_FILE" >&2; exit 1; }

read -r -p "Telegram ID владельца (число из @userinfobot): " OWNER_ID
[[ "$OWNER_ID" =~ ^[0-9]{5,15}$ ]] || { echo "ID владельца должен быть числом" >&2; exit 1; }

read -r -s -p "Токен бота от @BotFather (ввод скрыт): " BOT_TOKEN; echo
[[ "$BOT_TOKEN" =~ ^[0-9]{6,12}:[A-Za-z0-9_-]{30,}$ ]] || {
  echo "Не похоже на токен Bot API (ожидается <digits>:<35+ символов>)" >&2; exit 1; }

cp -a "$ENV_FILE" "$ENV_FILE.bak.$(date +%Y%m%d-%H%M%S)"

python3 - "$ENV_FILE" "$BOT_TOKEN" "$OWNER_ID" <<'PY'
import re, sys

path, token, owner = sys.argv[1:4]
text = open(path, encoding="utf-8").read()

def set_key(text: str, key: str, value: str) -> str:
    pattern = rf"(?m)^{key}=.*$"
    if re.search(pattern, text):
        return re.sub(pattern, f"{key}={value}", text, count=1)
    return text.rstrip() + f"\n{key}={value}\n"

text = set_key(text, "TELEGRAM_BOT_TOKEN", token)
text = set_key(text, "TELEGRAM_OWNER_USER_ID", owner)
text = set_key(text, "TELEGRAM_BOT_USERNAME", "manu_stylist_bot")
open(path, "w", encoding="utf-8").write(text)
PY

chmod 600 "$ENV_FILE"
echo "Готово. Токен сохранён (bot id ${BOT_TOKEN%%:*}), владелец $OWNER_ID."
echo "Бэкап: $ENV_FILE.bak.*"
echo "Дальше: cd /opt/anu-ai && sudo docker compose --profile bot up -d"
