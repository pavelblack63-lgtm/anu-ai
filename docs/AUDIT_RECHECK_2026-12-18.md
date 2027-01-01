> Исторический отчёт. Текущий запуск описан в инструкции по развёртыванию и ADR-007.

# Повторная проверка по AUDIT_AND_FIX.md — 2026-12-18

**HEAD:** `46919d5` (ветка `master`, рабочее дерево чистое, `origin/master` синхронизирован).
**Окружение проверки:** VPS с Docker Compose-стеком (`manu-*`), backend-тесты — на встраиваемом
PostgreSQL 18 + pgvector в `backend/.venv`, frontend — Node 22 / vitest.

## Финальные критерии (§8)

| # | Критерий | Статус | Доказательство |
| --- | --- | --- | --- |
| 1 | MANU корректно определяет доступность старый AI-исполнитель | PASS | `/api/v1/старый AI-исполнитель/health` → `{"ok": true, "status": "ok"}`; адаптер различает `ok`, `unreachable`, `timeout`, `unauthorized`, `protocol_error`, `not_configured` — `tests/test_adapters.py`, `tests/test_старый AI-исполнитель_network_contract.py` |
| 2 | старый AI-исполнитель API не открыт в публичный интернет | PASS | `ss -ltnp`: старый AI-исполнитель слушает `172.17.0.1:8642` (docker0), не `0.0.0.0`; все порты MANU опубликованы как `127.0.0.1:*` (`docker ps`); `test_старый AI-исполнитель_api_not_published_publicly_anywhere` |
| 3 | старый AI-исполнитель не получает Telegram publish token | PASS | адаптер передаёт только `input`/`instructions` + `Idempotency-Key`; `test_publish_token_not_used_in_старый AI-исполнитель_path`; токены ботов — только в `.env`/БД MANU |
| 4 | Ручная и фоновая публикация используют единый runtime-источник настроек | PASS | `routes/publishing.py:_service`, `workers/tasks.py:_publish_due_posts`, `/settings/public`, `/health` читают `AppSettingsService.publishing()` (БД → `.env`); `tests/test_publishing_settings_source.py` (7 тестов: канал из БД, смена канала, отсутствие токена/канала, секрет не течёт в API) |
| 5 | `publishing_enabled` проверяется во всех путях фактической отправки | PASS | guard в `PublishingService.publish()` в момент выполнения + проверка `resolved.ready` в воркере до вызова сервиса; `tests/test_publishing_enabled_guard.py` (7 тестов, включая «флаг выключен после enqueue» и «ошибка Telegram ≠ published»). Примечание: сам флаг — только ENV (`settings.publishing_enabled`), DB-переключателя нет; `AppSettingsService` отдаёт то же значение, расхождения источников нет |
| 6 | Неодобренный или изменённый после approval пост не публикуется | PASS | `PostService.assert_publishable()` (approval + `content_hash`) вызывается внутри `publish()` непосредственно перед отправкой; идемпотентность по `(post_id, content_hash)`; `tests/test_publishing_service.py`, `tests/test_posts.py`, `tests/test_e2e_flow.py` |
| 7 | Приватная диагностика защищена или обезличена | PASS | `/api/v1/telegram/status` и `/api/v1/publishing/status` — `Depends(require_owner)`; в ответах только `token_hint`; `tests/test_diagnostic_endpoints_auth.py` (7 тестов: 401/403/200 + body) |
| 8 | Уведомление модерации отправляется только после commit | PASS | `NotificationOutbox` (миграция `b4e6c2f8d1a3`), строка создаётся в транзакции `submit()`, отправка — `deliver_notification_outbox` (beat, 30 c); `tests/test_notification_outbox.py` (rollback не оставляет события, до commit не шлётся) |
| 9 | Outbox обеспечивает retry и идемпотентность | PASS | `attempts`/`max_attempts=5`, `last_error`, статусы `pending/sent/failed`; устаревшее событие (пост уже не `IN_REVIEW` или версия изменилась) → `failed` без отправки; `test_telegram_error_keeps_event_for_retry`, `test_event_failed_after_max_attempts`, `test_repeat_processing_does_not_duplicate`, `test_stale_event_not_delivered` |
| 10 | Rate limiting работает на login и AI endpoints | PASS | `app/api/rate_limit.py`: login 10/мин per-IP, AI 30/мин per-user (или per-IP), окно 60 c, `429` + `Retry-After`, доверенные прокси для `X-Forwarded-For`, Redis + in-process fallback с WARNING; `tests/test_rate_limit.py` (9 тестов, добавлен `test_window_resets_after_expiry`) |
| 11 | Семантика logout определена и протестирована | PASS | `POST /auth/logout` кладёт `jti` в denylist до `exp` (Redis TTL, in-process fallback); `app/core/token_revocation.py`; `tests/test_token_revocation.py` (8 тестов, включая повторный login после logout) |
| 12 | Для каждой роли существует однозначный канонический prompt | PASS | 11 ролей → `prompts/<role>/system.md`; плоские дубли удалены; `tests/test_prompts.py` (все роли, канонический файл, отсутствие дублей, fallback) |
| 13 | Документация Telegram-архива соответствует реальному процессу | PASS | `docs/TELEGRAM_ARCHIVE.md`; `tests/test_import_sample_archive.py` (7 тестов на синтетическом `tests/fixtures/sample_export.json`, идемпотентность, `.gitignore`) |
| 14 | CI запускает реальные тесты | PASS | `.github/workflows/ci.yml` активен; прогон [50288391815](https://github.com/pavelblack63-lgtm/anu-ai/actions/runs/50288391815) на `0dfe1c5`: backend (ruff + pytest на embedded PostgreSQL) и frontend (vitest + tsc + vite build) — success; по пути исправлены `f3c9892` (filterwarnings starlette 0.41.3) и `0dfe1c5` (тестовый SECRET_KEY в conftest) |
| 15 | GAP-ANALYSIS актуален для текущего commit | PASS | Обновлён: 377 passed / 26 skipped, HEAD `46919d5`, перечень коммитов после этапа 10; исторический снимок от 29.11 помечен как исторический |
| 16 | Полный доступный набор тестов проходит | PASS | `ruff check .` → `All checks passed!`; `pytest -q` → **377 passed, 26 skipped**; frontend `npm test` → 8 passed, `tsc --noEmit` и `vite build` — ok (Docker-сборка) |
| 17 | Нет незапланированных изменений API, БД, бизнес-логики или UI | PASS | Схема: только новые таблицы `notification_outbox` (`b4e6c2f8d1a3`) и `content_plan_items` (`d6e9f2a4b7c1`), старые миграции не трогались; API — только новые endpoints (`/content-plan`, `/content-plan/proportions`); UI — новые страницы, существующие не переработаны; prompt-тексты и Brand Voice не менялись |
| 18 | Нет секретов и приватных данных в Git | PASS | `git grep` по шаблонам токенов находит только очевидные тестовые фейки (`111111111:AAHdb_publish_token_…`); `.env`, `result.json`, `*.pem` не в индексе; `.gitignore`: `.env*`, `data/import/source/*` |
| 19 | Подготовлен итоговый отчёт с ограничениями | PASS | `docs/AUDIT_FIX_REPORT.md` (этапы 0–11 + «Дополнительно») и этот файл |

## Этапы 0–11 — сводно

| Этап | Статус | Подтверждение на HEAD |
| --- | --- | --- |
| 0. Baseline | PASS | `docs/AUDIT_FIX_REPORT.md` (ветка, SHA, команды, исходные падения) |
| 1. MANU ↔ старый AI-исполнитель | PASS | адаптер под реальный контракт `/v1/runs`, `extra_hosts: host-gateway`, `старый AI-исполнитель_BASE_URL=…/p/manu`, статусы честные, `test_adapters.py` + `test_старый AI-исполнитель_network_contract.py` |
| 2. Единый источник настроек | PASS | `AppSettingsService.publishing()` во всех потребителях, `test_publishing_settings_source.py` |
| 3. `publishing_enabled` в фоне | PASS | guard в `PublishingService.publish()` + `resolved.ready` в воркере, `test_publishing_enabled_guard.py` |
| 4. Диагностические endpoints | PASS | `require_owner` на обоих, `test_diagnostic_endpoints_auth.py` |
| 5. Transactional outbox | PASS | таблица + воркер + retry/stale-защита, `test_notification_outbox.py` |
| 6. Rate limiting | PASS | Redis/память, 429 + Retry-After, доверенные прокси, `test_rate_limit.py` |
| 7. JWT logout | PASS | `jti` denylist до `exp`, `test_token_revocation.py` |
| 8. Канонические prompts | PASS | 11 ролей → `prompts/<role>/system.md`, `test_prompts.py` |
| 9. Документация архива | PASS | `docs/TELEGRAM_ARCHIVE.md`, `test_import_sample_archive.py` |
| 10. CI и GAP-ANALYSIS | PASS | `.github/workflows/ci.yml`, зелёный прогон 50288391815 на `0dfe1c5`; GAP актуализирован |
| 11. Сквозная регрессия | PASS | A — `test_auth.py` + живой login/logout; B — `test_notification_outbox.py`, `test_posts.py`; C — живая публикация `t.me/manustylist/3313` + `test_e2e_flow.py`; D — `test_worker_skips_due_posts_when_flag_off`; E — `test_adapters.py` + живой `/старый AI-исполнитель/health`; F — `test_rate_limit.py` (включая окно восстановления) |

## Что сделано в ходе этой перепроверки

- Добавлен недостающий тест сценария F.4: `tests/test_rate_limit.py::test_window_resets_after_expiry`
  (после окна 60 c доступ восстанавливается).
- `docs/AUDIT_FIX_REPORT.md`: статус этапа 10 исправлен на PARTIAL (BLOCKED на активации CI),
  дополнена строка F этапа 11.
- `docs/GAP-ANALYSIS.md`: актуальные цифры тестов (377 passed / 26 skipped), HEAD `46919d5`,
  список коммитов после этапа 10.

## Ограничения (остаются)

- 26 skipped-тестов требуют приватный `data/import/source/result.json` (2537 сообщений).
- Rate limiting и denylist `jti` при недоступном Redis деградируют в in-process (WARNING в лог):
  при одном процессе API поведение эквивалентно, при нескольких — лимиты раздельные.
- E2E-публикация в отдельный тестовый канал не выполнялась (нужно отдельное разрешение).

> Последующая проверка уточнила пункты о параллельной доставке, отзыве
> при сбоях Redis и приёмке отдельного канала. Актуальный статус:
> [AUDIT_CLOSEOUT.md](AUDIT_CLOSEOUT.md).
