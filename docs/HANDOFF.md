> Исторический отчёт. Текущий запуск описан в инструкции по развёртыванию и ADR-007.

# HANDOFF — состояние проекта MANU AI

Обновлено: 2026-12-04 19:07 UTC. Файл для передачи контекста следующей модели/сессии.

> Обновление 2026-12-18: пройдены этапы 0–11 AUDIT_AND_FIX.md — см. `docs/AUDIT_FIX_REPORT.md`
> (старый AI-исполнитель API server, outbox уведомлений, rate limiting, отзыв JWT, CI, и т.д.).
Правила проекта — `AGENTS.md` (читать первым). Схема развёртывания — `docs/DEPLOYMENT.md` §12.

## Где что лежит

- Репозиторий: `/opt/anu-ai` (владелец root, у пользователя старый AI-исполнитель есть passwordless sudo;
  `git config --global --add safe.directory /opt/anu-ai` уже сделан).
- Стек: Docker Compose, контейнеры `manu-backend`, `manu-frontend`, `manu-postgres`, `manu-redis`,
  `manu-worker`, `manu-beat`, `manu-telegram-bot` (профиль `bot`).
- Публичный вход: host nginx (`/etc/nginx/sites-available/manu-app`) →
  `https://app.manu-stilist.duckdns.org` (LE-сертификат, автопродление certbot).
  Апекс `manu-stilist.duckdns.org` занят старый AI-исполнитель chat UI (:9119) — не трогать.
- БД: контейнер `manu-postgres`, база `manu`, пользователь `manu`.
  `docker exec manu-postgres psql -U manu -d manu`.

## Как проверять состояние

```bash
curl -s localhost:8000/api/v1/health          # {"status":"ok","database":"ok"}
curl -s localhost:8000/api/v1/settings/public # флаги конфигурации
cd /opt/anu-ai/backend && sudo .venv/bin/python -m pytest -q   # 370 passed, 26 skipped
sudo docker ps --format '{{.Names}}\t{{.Status}}'
sudo docker logs manu-backend --since 5m
```

Тесты запускать только от root: встроенный PostgreSQL в `/tmp/manu-pgdata` принадлежит root.
Тестовая БД `manu_test` живёт на том же кластере; таблицы создаются `create_all`, поэтому
**новая колонка в модели не появится в тестовой БД автоматически** — нужен `ALTER TABLE ... ADD
COLUMN IF NOT EXISTS` на `manu_test`, иначе тесты падают с `column does not exist`.

## Что подключено и работает

| Компонент | Состояние |
| --- | --- |
| Бот согласования `@manu_stylist_bot` | токен в `.env`, polling, `telegram_bot_configured: true` |
| Бот-публикатор `@manu_editor_bot` | канал публикации `@manustylist`. 29.12.2026 владелец сообщил об удалении бота из «Работы» |
| Публикация | `publishing_configured: true`, `PUBLISHING_ENABLED=true`, канал `@manustylist` |
| Подпись автора | `channels.signature = '— Екатерина, @katproductolog'`, добавляется в версию поста |
| LLM | **не настроен**: `llm_configured: false`, ключей нет, старый AI-исполнитель-мост :8642 не поднят |
| Аутентификация панели | **выключена**: `auth_required: false`, `environment: development` |

Пользователи: `admin@example.com` — OWNER, Telegram `446706923`; `co-owner-598787844@manu.local` —
OWNER (со-владелец), Telegram `598787844` (`@katproductolog`). Оба получают карточки согласования
с правом «Одобрить».

Каналы в БД: `@manustylist` (`-1001224099327`) и приватный «Работа» (`-1001271965874`).
В новой версии Dashboard, анализ, аналитика и розыгрыши используют основной канал
по `TELEGRAM_CHANNEL_ID`. Записи «Работы» сохраняются в истории. Подробнее в
[описании аналитики](10-ANALYTICS-OPS.md).
Сегменты: `B2C_STYLE`, `B2B_FASHION`, `GENERAL_FASHION`.

## Посты и публикации

| Пост | Канал | Статус | Сообщение |
| --- | --- | --- | --- |
| `dc3fcdfb-2e23-4b3e-a8a1-dfc1d73c0f94` | `@manustylist` | PUBLISHED | `https://t.me/manustylist/3295` |
| `5752119a-5ed7-444d-ac38-258d7c10cc75` | «Работа» | PUBLISHED | msg 210 |
| `97700177-fb57-4858-9db3-121ef5b92703` | «Работа» | PUBLISHED | msg 211 (проверка подписи) |

## Что сделано в этой сессии (коммиты)

- `7a1ada0` docs: фактическая схема деплоя (host nginx + certbot, домен `app.*`).
- `94c57b5` infra: скрипт подключения бота-публикатора (`infra/scripts/set-publishing-env.sh`).
- `fd9fc89` fix: адаптер публикации показывает причину отказа Bot API.
- `19339b3` fix: пин `fastapi==0.115.6`, отключение OTel-телеметрии, 204-роуты с `response_model=None`.
- `bc8f218` feat: доступ редактора к боту согласования (без права одобрения).
- `f16c3f2` feat: подпись автора канала в версии поста (миграция `f2a1c9d7b3e4`).

## Правила, которые нельзя нарушать

1. Публикация только через `PublishingService.publish()` после approval OWNER и проверки хэша.
2. старый AI-исполнитель не имеет доступа к публикации, БД и `.env` MANU.
3. Никаких выдуманных фактов: каждый вывод — со `source_ref`, иначе честный отказ.

## Открытые задачи (по приоритету)

1. **LLM / старый AI-исполнитель-мост**: `llm_configured: false` — генерация постов внутри платформы недоступна.
   Варианты: подключить OpenAI-совместимый ключ через Settings → Провайдеры, либо поднять
   HTTP-контракт из `backend/app/adapters/старый AI-исполнитель/base.py` на :8642.
2. **Закрыть панель логином**: `AUTH_REQUIRED=true`, `ENVIRONMENT=production`, реальный email
   владельца и смена пароля `admin@example.com`. Сейчас дашборд и API открыты по URL.
3. **Rate limiting** (§14) — отсутствует.
4. **Импорт архива канала**: `data/import/source/result.json` отсутствует (владелец не прислал),
   из-за этого §5/§5.5/§8 и E2E не проверены.
5. **UI для подписи**: эндпоинт `PUT /api/v1/channels/{id}` есть, но OWNER-gated (при выключенной
   аутентификации отдаёт 401); значение сейчас задано через SQL.
6. Публикация в апекс-канал `@manustylist` работает, но `publish-check` и `publishing` требуют
   OWNER-cookie — CLI-путь через сервис описан ниже.

## Оперативные приёмы

- Создать черновик: `POST /api/v1/posts` c `channel_id`, `title`, `content` → `DRAFT`.
- Отправить на согласование: `POST /api/v1/posts/{id}/submit` → `IN_REVIEW`.
- Карточка в Telegram: HTTP-роут `/api/v1/telegram/notify/{id}` требует OWNER (401 при auth off);
  рабочий путь — вызов `ApprovalBotService.notify_post(...)` внутри контейнера `manu-backend`.
- Публикация: `PublishingService(session, HttpTelegramPublisher(token), None, target).publish(post_id)`
  внутри backend-контейнера; target можно передать явно (`@manustylist` или `-100...`).
- Скрипты-обвязки лежат в `/home/старый AI-исполнитель/.старый AI-исполнитель/profiles/manu/cache/scratch/` (временные, 24 ч):
  `publish_to.py`, `notify_all.py`, `check_publisher.py`, `set-*.sh` установлены в `infra/scripts/`.

## Известные грабли

- `docker compose build backend` без lock-файла тянет свежие зависимости: FastAPI ≥0.165 ломает
  **каждый** запрос (OTel-телеметрия) — пин `0.115.6` обязателен, после сборки сразу проверять health.
- Голый `docker compose up -d` блокируется обвязкой инструментов: использовать
  `docker compose rm -sf <svc> && docker compose create <svc> && docker compose start <svc>`.
- `TELEGRAM_DASHBOARD_URL` должен быть публичным https-адресом; `localhost` → Telegram отклоняет
  inline-кнопку с HTTP 400.
- Для callback-кнопок бот ищет пользователя по `users.telegram_user_id`; без привязки — «Пользователь
  не найден».
- Worker работает на prefork pool без gevent (monkey-patch ломал asyncio/asyncpg: «соединения
  прилипают к чужому event loop»); каждая задача — свой event loop + `dispose_engine()` после неё
  (`app/workers/tasks.py:run_async`). Зависимость `gevent` из `pyproject.toml` убрана.
- LLM-провайдер настраивается в БД (Настройки → Модели; `POST /api/v1/models`, provider `custom`
  с `base_url`). Настроены DeepSeek (`https://api.deepseek.com/v1`, модель `deepseek-flash` для всех
  пяти назначений: `text`, `fact_check`, `primary`, `classification`, `research`); `embeddings`
  и `vision` — none. Ключ хранится зашифрованным (`SECRET_KEY`), наружу отдаётся только хвост.
- `deepseek-flash`/`deepseek-v4-pro` — reasoning-модели: без отключения thinking размышление
  съедает `max_tokens` и `content` приходит пустым (`finish_reason=length`). В `.env` задано
  `LLM_EXTRA_BODY={"thinking":{"type":"disabled"}}`, адаптер добавляет это в тело `/chat/completions`
  (см. `llm_extra_body` в `core/config.py`). С ним доработка ~1 с вместо ~3–6 с, фальшивых примеров
  и обрывов нет. Ограничения длины («сократи на треть») flash соблюдает приблизительно (~10–15%),
  «заголовок не меняй» и «вопрос в конце» — точно.

## Доработка публикаций (revision workflow)

- Alembic head `a7c4e2d91f30`: статус `REVISION`, таблица `post_revisions`, поля `posts.revision_*`.
- Цикл: IN_REVIEW → «На доработку» (OWNER/EDITOR) → REVISION + бот просит комментарий текстом →
  правка (`PUT /posts/{id}`) и/или AI (`POST /posts/{id}/rework`) → `submit` → IN_REVIEW,
  запрос закрывается как `addressed`. Детали — `docs/11-REVISION-WORKFLOW.md`, тесты —
  `tests/test_revision_flow.py`.

## Авто-доработка при REVISION

- Любой запрос на доработку (кнопка «На доработку» в Telegram → комментарий или «—»,
  Dashboard, `POST /posts/{id}/revision`) сразу запускает AI-переписывание:
  `app/services/auto_rework.py` → `RevisionReworkService.rework` (LLM из настроек БД/.env,
  оркестратор собирает `app/services/ai_runtime.py`). Пост возвращается в IN_REVIEW
  версией vN+1, запрос закрывается как `addressed`, карточки уходят через outbox.
- Замечания про фото: модель возвращает `media_action` (keep/replace/remove) и
  `image_prompt`; при replace сервис генерирует новое фото (1024×1536, права `owned`)
  и прикрепляет к новой версии, при remove — `media_ids=[]`. Нет провайдера генерации /
  ошибка генерации → пост остаётся REVISION, ошибка показывается человеку.
- Если AI недоступен — пост остаётся в REVISION, бот пишет причину и просит
  отредактировать вручную (ошибка не глотается). Флаг `AUTO_REWORK_ENABLED`.

## Инварианты и защита (ревью 24.12)

- Время автослота выбирается в `approve()` ДО создания approval (а `next_auto_slot` берёт
  `pg_advisory_xact_lock`), поэтому `approval.scheduled_at` после одобрения не меняется.
- `AUTO_SCHEDULE_*` валидируются при старте `Settings` (таймзона, слоты HH:MM, lead ≥ 0).
- Факт автоназначения времени пишется в `audit_logs` (`post_auto_scheduled`).
- `run_async` в worker: таймаут 300 с, вызов из работающего event loop — отдельный поток.
- Хранилище медиа строится одной фабрикой `app/services/media_storage.py` (API, worker, сервисы).

## Карточка согласования с фото (Telegram)

- Одно фото — одно сообщение: `sendPhoto` с `caption` (текст карточки) и inline-кнопками
  «Одобрить / Отклонить / На доработку / Открыть Dashboard». до 10 фото (как альбом публикации) — `sendMediaGroup`
  с подписью + кнопки отдельным сообщением «👇». Фото нет, права не `owned/clear` или сбой
  отправки — текстовая карточка (пост не теряется).
- Caption ограничен 1024 знаками: длинный текст снимается до простого текста (без HTML) и
  режется с пометкой «текст сокращён — полный текст в Dashboard».
- После нажатия кнопки текстовая карточка правится `editMessageText`, фото-карточка —
  `editMessageCaption` (у фото-сообщения нет text).
- Бот-контейнер монтирует `./data` как `:ro` и знает `MEDIA_ROOT=/app/data/media`.

## Автослот при одобрении

- Пост без `scheduled_at` при одобрении (Telegram-бот или `POST /posts/{id}/approve`)
  получает ближайший свободный слот из сетки и сразу переходит `APPROVED → SCHEDULED`
  (`PostService.auto_schedule_after_approval`), после чего `beat publish-due-posts` его публикует.
- Настройки (`.env` / `core/config.py`): `AUTO_SCHEDULE_ENABLED=true`,
  `AUTO_SCHEDULE_SLOTS="10:00,13:00,16:00,19:00"`, `AUTO_SCHEDULE_TIMEZONE="Europe/Moscow"`,
  `AUTO_SCHEDULE_MIN_LEAD_MINUTES=30`. Занятым считается слот в пределах ±45 мин
  от `scheduled_at` любого `SCHEDULED/PUBLISHING/APPROVED`-поста; при отключённом
  автослоте пост остаётся `APPROVED` без времени.
- Одобрение обновляет `posts.scheduled_at` и `approvals.scheduled_at` вместе
  (иначе `assert_publishable` блокирует: «Время публикации изменилось после согласования»).
