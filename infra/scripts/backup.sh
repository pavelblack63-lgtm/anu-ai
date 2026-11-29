#!/usr/bin/env bash
# Backup PostgreSQL + медиа. Запуск: из любого места, переменные из окружения.
# Секреты не печатаются. Пример cron: 0 3 * * * /app/infra/scripts/backup.sh
set -euo pipefail

BACKUP_DIR="${BACKUP_DIR:-/app/data/backups}"
MEDIA_ROOT="${MEDIA_ROOT:-/app/data/media}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-30}"
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

# Safety guard: rotation is permitted only under a dedicated backup directory.
if [[ -z "${BACKUP_DIR}" || "${BACKUP_DIR}" == "/" || "${BACKUP_DIR}" == "/app" || "${BACKUP_DIR}" == "/app/data" ]]; then
  echo "BACKUP_DIR must be a dedicated subdirectory (not /, /app or /app/data)" >&2
  exit 2
fi
mkdir -p "${BACKUP_DIR}"
BACKUP_DIR="$(cd "${BACKUP_DIR}" && pwd -P)"
OUT="${BACKUP_DIR}/${STAMP}"

if ! [[ "${RETENTION_DAYS}" =~ ^[0-9]+$ ]]; then
  echo "BACKUP_RETENTION_DAYS must be a non-negative integer" >&2
  exit 2
fi

if [[ -z "${PGDATABASE:-}" ]]; then
  echo "PGDATABASE не задан" >&2
  exit 2
fi

mkdir -p "${OUT}"

# PostgreSQL (PGHOST/PGPORT/PGUSER/PGPASSWORD берутся из окружения)
pg_dump --format=custom --no-owner --file="${OUT}/db.dump" "${PGDATABASE}"

# Медиа (если каталог существует). Архив хранится относительно корня медиа,
# чтобы восстановление не зависело от имени/пути каталога.
if [[ -d "${MEDIA_ROOT}" ]]; then
  tar -czf "${OUT}/media.tar.gz" -C "${MEDIA_ROOT}" .
fi

# Манифест целостности
( cd "${OUT}" && sha256sum ./* > SHA256SUMS )

# Ротация: remove only directories created by this script (UTC timestamp names).
find "${BACKUP_DIR}" -mindepth 1 -maxdepth 1 -type d \
  -regextype posix-extended -regex '.*/[0-9]{8}T[0-9]{6}Z' \
  -mtime +"${RETENTION_DAYS}" -exec rm -rf -- {} +

echo "backup: ${OUT}"
