#!/usr/bin/env bash
# Восстановление из backup-каталога: restore.sh <каталог>
# Требует явного подтверждения: CONFIRM_RESTORE=yes
set -euo pipefail

SRC="${1:-}"
if [[ -z "${SRC}" || ! -f "${SRC}/db.dump" ]]; then
  echo "Использование: restore.sh <каталог-backup>" >&2
  exit 2
fi
if [[ "${CONFIRM_RESTORE:-}" != "yes" ]]; then
  echo "Восстановление перезапишет данные. Установите CONFIRM_RESTORE=yes." >&2
  exit 3
fi
if [[ -z "${PGDATABASE:-}" ]]; then
  echo "PGDATABASE не задан" >&2
  exit 2
fi

if [[ -f "${SRC}/SHA256SUMS" ]]; then
  ( cd "${SRC}" && sha256sum -c SHA256SUMS )
fi

pg_restore --clean --if-exists --no-owner --dbname="${PGDATABASE}" "${SRC}/db.dump"

MEDIA_ROOT="${MEDIA_ROOT:-/app/data/media}"
if [[ -f "${SRC}/media.tar.gz" ]]; then
  mkdir -p "${MEDIA_ROOT}"
  tar -xzf "${SRC}/media.tar.gz" -C "${MEDIA_ROOT}"
fi

echo "restore: ${SRC} -> ${PGDATABASE}"
