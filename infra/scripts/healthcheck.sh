#!/usr/bin/env bash
# Быстрый healthcheck MANU AI: readiness + (опционально) расширенный статус.
set -euo pipefail

BASE_URL="${MANU_BASE_URL:-http://127.0.0.1:8000}"
TOKEN="${MANU_API_TOKEN:-}"

curl -fsS "${BASE_URL}/api/v1/health/ready" >/dev/null

if [[ -n "${TOKEN}" ]]; then
  curl -fsS -H "Authorization: Bearer ${TOKEN}" \
    "${BASE_URL}/api/v1/health/detailed?probe_hermes=true" >/dev/null
fi

echo "ok: ${BASE_URL}"
