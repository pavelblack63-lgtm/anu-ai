#!/usr/bin/env bash
# Прописывает бота-публикатора и канал в /opt/anu-ai/.env.
# Токен вводится скрыто и не попадает в history/ps.
#
#   sudo bash infra/scripts/set-publishing-env.sh
#
# После запуска: sudo docker compose up -d backend worker beat
set -euo pipefail

ENV_FILE="${ENV_FILE:-/opt/anu-ai/.env}"
[[ -f "$ENV_FILE" ]] || { echo "Нет файла $ENV_FILE" >&2; exit 1; }

read -r -p "Канал публикации [@manustylist]: " CHANNEL
CHANNEL="${CHANNEL:-@manustylist}"
[[ "$CHANNEL" =~ ^@[A-Za-z0-9_]{4,64}$|^-?[0-9]{6,20}$ ]] || {
  echo "Канал должен быть @username или числовым id" >&2; exit 1; }

read -r -s -p "Токен бота-публикатора (@manu_editor_bot, ввод скрыт): " PUB_TOKEN; echo
[[ "$PUB_TOKEN" =~ ^[0-9]{6,12}:[A-Za-z0-9_-]{30,}$ ]] || {
  echo "Не похоже на токен Bot API (ожидается <digits>:<35+ символов>)" >&2; exit 1; }

cp -a "$ENV_FILE" "$ENV_FILE.bak.$(date +%Y%m%d-%H%M%S)"

python3 - "$ENV_FILE" "$PUB_TOKEN" "$CHANNEL" <<'PY'
import re, sys

path, token, channel = sys.argv[1:4]
text = open(path, encoding="utf-8").read()

def set_key(text: str, key: str, value: str) -> str:
    pattern = rf"(?m)^{key}=.*$"
    if re.search(pattern, text):
        return re.sub(pattern, f"{key}={value}", text, count=1)
    return text.rstrip() + f"\n{key}={value}\n"

text = set_key(text, "TELEGRAM_PUBLISH_TOKEN", token)
text = set_key(text, "TELEGRAM_PUBLISH_CHANNEL", channel)
text = set_key(text, "PUBLISHING_ENABLED", "true")
open(path, "w", encoding="utf-8").write(text)
PY

chmod 600 "$ENV_FILE"
echo "Готово. Бот-публикатор ${PUB_TOKEN%%:*}, канал $CHANNEL."
echo "Бэкап: $ENV_FILE.bak.*"
echo "Дальше: cd /opt/anu-ai && sudo docker compose up -d backend worker beat"
