> Исторический отчёт. Текущий запуск описан в инструкции по развёртыванию и ADR-007.

# GAP-ANALYSIS — MASTER PROMPT v1.0 vs реализация

**Дата:** 2026-11-29
**Метод:** построчная сверка разделов §1–§23 с фактическим состоянием репозитория
`/opt/anu-ai`, живой БД (`pg_tables`, 27 таблиц), живого API (`/openapi.json`,
94 пути) и прогона тестов (`pytest`: 270 passed, 26 skipped).

**Статус:** ниже — исторический снимок на 2026-11-29; актуальная картина — раздел «Актуализация» в конце документа.

**Статусы:** ✅ реализовано · ⚠️ частично / расхождение · ❌ отсутствует

---

## Сводка

| § | Требование | Статус | Комментарий |
| --- | --- | --- | --- |
| 1 | Роль команды разработчиков | ✅ | — |
| 2 | Исходные условия, аудит среды | ✅ | 2 vCPU, 3.8 GB RAM, 29 GB free |
| 3.1 | старый AI-исполнитель Agent развёрнут отдельной системой | ❌ | старый AI-исполнитель не установлен как отдельный сервис; `старый AI-исполнитель_BASE_URL=http://host.docker.internal:8642` не отвечает (`ss -ltn` — 0 слушателей) |
| 3.2 | MANU — самостоятельное приложение | ✅ | своя БД, свои модели, `.env` |
| 3.3 | `старый AI-исполнитель` + fallback на LLM | ⚠️ | адаптер есть (`adapters/старый AI-исполнитель/http_adapter.py`, протокол в `base.py`), fallback на OpenAI-совместимый LLM есть; но реальный старый AI-исполнитель-эндпоинт не поднят — интеграция не подтверждена живым вызовом |
| 4 | 18 функций платформы | ⚠️ | 12 из 18 покрыты кодом, 6 зависят от отсутствующих модулей (см. §6.4, §8, §9) |
| 5 | Анализ канала по `result.json` | ❌ | парсер и сервис импорта готовы (`services/telegram_import.py`, 12 тестов), но самого файла `data/import/source/result.json` в репозитории нет — только `.gitkeep` |
| 5.2 | 3 сегмента (B2C_STYLE / B2B_FASHION / GENERAL_FASHION) | ⚠️ | таблица `audience_segments` есть, сидирования трёх сегментов нет |
| 5.3 | Управляемые рубрики | ✅ | CRUD `/api/v1/analysis/rubrics` (префикс отличается от §13) |
| 5.4 | Brand Voice Profile | ✅ | `brand_voice_profiles`, `brand_voice_examples`, `/api/v1/analysis/brand-voice` |
| 5.5 | Извлечение знаний из архива | ⚠️ | `knowledge_documents`/`knowledge_chunks` + `/knowledge`; без архива не проверено |
| 6.1 | Dashboard | ✅ | `/api/v1/dashboard`, страница `Dashboard.tsx` |
| 6.2 | Контент-стратегия | ✅ → ⚠️ | 2026-12-18: `/api/v1/content-plan` (пункты плана) и `/content-plan/proportions` (цель/план/факт по рубрикам) + страница «Контент-план»; сезонность — через `rubrics.seasonality` |
| 6.3 | Генератор идей | ✅ | `/api/v1/analysis/ideas`, `idea_generator.py` |
| 6.4 | Research Engine | ✅ | `/api/v1/research`: источники (URL, автор, даты, тип, доверие, тезисы, темы), утверждения FACT/INTERPRETATION/FORECAST/OPINION, привязка к публикации, ручная сверка OWNER. Правила: FACT требует доверия ≥ 3, числовые рыночные утверждения — источника statistics/report/study с доверием ≥ 4, ссылки-заглушки запрещены. 26 тестов |
| 6.5 | Генератор публикаций (11 режимов) | ⚠️ | `/agents/run` + `agents/roles.py`; 11 режимов как явные параметры не выделены |
| 6.6 | Fact Checking | ⚠️ | роль `fact_checker` + промпт-заглушка 682 B; отдельного модуля проверки с блокировкой нет |
| 6.7 | Image Engine | ⚠️ | `/media`, генерация `adapters/media/anymodel.py`, поиск `adapters/media/pexels.py` (Pexels API, лицензия и автор в результате); ключи и модели настраиваются в UI (`/settings`). Без ключей → 503 (честный отказ). Нет: скачивание в медиатеку в один клик из результатов поиска |
| 6.8 | Редактор с предпросмотром Telegram | ⚠️ | TipTap в зависимостях, `posts` версии + `editor_doc`; нет отдельной страницы предпросмотра Telegram-разметки |
| 6.9 | Контент-календарь | ✅ | `/api/v1/calendar`, `Calendar.tsx` |
| 6.10 | Approval Engine (10 статусов, hash, инвалидация) | ✅ | 20+ тестов: `test_changed_after_approval_cannot_publish`, `test_hash_tampering_blocks_publish`, `test_cancel_blocks_publish`, `test_only_owner_can_approve` |
| 6.11 | Telegram Approval Bot | ⚠️ → ✅ | сервис и вебхук были; отдельного процесса/контейнера не было — **создан в этом проходе** (`telegram_bot/main.py`, long polling) |
| 6.12 | Publishing Engine | ✅ | `/api/v1/publishing`, идемпотентность, `needs_review` при неопределённом ответе; **фоновая публикация по расписанию добавлена** (`app/workers/tasks.py`) |
| 7 | 11 специализированных ролей | ⚠️ | `agents/roles.py` + 11 каталогов в `prompts/`, но объём промптов 439–1210 байт (7.6 КБ суммарно) — это заглушки, а не инструкции уровня §7 |
| 8 | База знаний, RAG, актуальность | ⚠️ | pgvector, `/knowledge`, embeddings; нет разметки «постоянные/сезонные/устаревающие» |
| 8.1 | Обучение на правках владельца | ✅ | `post_versions` + diff + `editor_doc` |
| 9 | Web Dashboard | ⚠️ | 9 страниц: Dashboard, Assistant, Posts, Calendar, Analytics, Media, Analysis, Settings, Audit. `/settings` теперь рабочий: AI-провайдеры (LLM-конфиги, поиск и генерация изображений), Telegram-бот согласования (токен, ID владельца, dashboard URL) и публикация (токен, канал) настраиваются формой, с проверкой живым запросом (getMe/getChat, ключ Pexels). Нет: Контент-план, Идеи, Research, База знаний, AI Agents, Модели как отдельные страницы |
| 9.3 | AI Assistant (чат с Orchestrator) | ⚠️ | `Assistant.tsx` + `/agents/run`; прогресс/роли/источники в UI не проверены |
| 10 | Управление моделями | ✅ | `model_configs` + `model_calls`, `/api/v1/models` (7 путей, 10 операций): провайдеры, назначения (7 типов), приоритеты/fallback-цепочка, проверка соединения, лимиты/таймаут/стоимость, ключи шифруются (Fernet из SECRET_KEY) и не возвращаются API. Журнал вызовов с токенами и расчётом затрат, сводка `/models/usage`. Runtime-выбор: конфиг из БД реально управляет вызовами, `.env` — fallback |
| 11 | Стек | ✅ | FastAPI/SQLAlchemy/Alembic/PostgreSQL/pgvector/Redis; Celery **добавлен** (отсутствовал) |
| 12 | 23 сущности БД | ⚠️ | 27 таблиц; нет `agent_tasks`, `content_metrics`; сверх спеки — `app_settings`, `model_calls`, `brand_voice_profiles`, `brand_voice_examples`, `message_themes`, `telegram_approval_messages` |
| 13 | 24 группы API | ⚠️ | 21 группа есть. Нет: `/approvals`, `/audiences`, `/content-plan`, `/ideas`, `/rubrics` — часть логики живёт под `/analysis`. `/research` (9 путей) и `/models` (7 путей, включая журнал и сводку затрат) реализованы |
| 14 | Безопасность | ⚠️ | RBAC, argon2, JWT, audit, валидация MIME/размера есть; **rate limiting отсутствует**; контейнеры переведены на non-root |
| 15 | Структура репозитория | ⚠️ | добавлены `telegram_bot/`, `backend/app/workers/`, `infra/docker/Dockerfile.*`, `docs/DATABASE.md`, `docs/API.md`; нет `skills/`, `infra/caddy/`, `data/media|exports|backups` |
| 16 | Docker Compose | ⚠️ → ✅ | сборка была невозможна (нет Dockerfile), healthcheck backend смотрел на `/health` (404), context бота отсутствовал — **исправлено** |
| 17 | Unit / Integration / E2E | ⚠️ | 168 unit/integration проходят; E2E сценария (§17) нет — требует архива и тестового канала |
| 18 | Этапы 0–10 + ADR-001…006 | ✅ | все 6 ADR на месте |
| 19 | Правила работы | ✅ | соблюдаются (в этом проходе — тоже) |
| 21 | Критерии готовности | ⚠️ | 12 из 26 выполнено, остальное упирается в старый AI-исполнитель, архив и отсутствующие модули |

---

## Что исправлено в этом проходе

1. `backend/pyproject.toml` — объявлены импортируемые, но не заявленные зависимости
   (`PyJWT`, `argon2-cffi`, `pgvector`), добавлен extra `worker` (`celery[redis]`,
   `redis`, `celery-redbeat`), исправлен `readme = "../README.md"` (ломал `pip install -e .`).
2. `backend/app/workers/` — создано Celery-приложение и задача `publish_due_posts`
   (свип SCHEDULED-постов с публикацией только через `PublishingService`, §6.12).
   Проверено живым worker'ом: `ping → pong`, `publish_due_posts → {'due': 0, ...}`.
3. `telegram_bot/` — отдельный процесс long polling для бота согласования (§6.11),
   использует тот же `ApprovalBotService`, что и вебхук.
4. `backend/app/adapters/telegram/http_bot.py` — добавлен `get_updates`.
5. `backend/app/core/config.py` — `redis_url`, `celery_broker_url`, `celery_result_backend`,
   `publish_sweep_interval`.
6. `infra/docker/Dockerfile.backend|frontend|bot`, `frontend/nginx.conf` — сборка стека.
7. `docker-compose.yml` — healthcheck backend на `/api/v1/health`, healthcheck frontend
   без `curl` (в `nginx:alpine` его нет), контекст сборки бота.
8. `docs/DATABASE.md`, `docs/API.md` — сгенерированы из живой БД и OpenAPI (были заявлены
   в §15, но отсутствовали).
9. **Research Engine (§6.4)** — модели `research_sources`/`research_claims`, миграция
   `b7c31f0d9a42`, сервис `app/services/research.py`, 9 роутов `/api/v1/research`,
   26 тестов. Правила §6.4 зашиты в сервис: без источника утверждение не создаётся,
   FACT требует доверия ≥ 3, числовые утверждения о спросе/продажах/марже — источника
   statistics/report/study с доверием ≥ 4, ссылки-заглушки (example.com) отклоняются,
   ручная сверка — только OWNER, правка текста сбрасывает сверку.
10. **Управление моделями (§10)** — таблица `model_configs`, миграция `c3d94a1e7f21`,
    сервис `app/services/model_configs.py`, 7 путей `/api/v1/models`, 25 тестов.
    Ключи провайдеров шифруются (Fernet, ключ из `SECRET_KEY`) и не возвращаются API;
    назначения моделей по типу задачи, приоритеты и fallback-цепочка, проверка
    соединения реальным HTTP-запросом, лимиты/таймаут/стоимость. Значения из `.env`
    (`LLM_*_MODEL`) работают как fallback, пока в БД нет конфига.
11. **Журнал вызовов и затраты (§10)** — таблица `model_calls` (миграция `d5e07b3c9a18`),
    обёртка `RecordingLLMAdapter` над LLM-адаптером, расчёт стоимости по ценам
    конфига, `GET /models/calls` и `GET /models/usage`. Ошибка записи в журнал
    не ломает вызов; при отсутствии цен стоимость остаётся NULL, а не выдумывается.
12. **Runtime-выбор модели (§10)** — `get_llm_adapter_current`: включённый конфиг из
    `model_configs` управляет реальными вызовами (base_url, модель, ключ, таймаут),
    `.env` остаётся fallback. Исправлен дефект: `base_url` и `api_key` собирались
    из разных провайдеров, из-за чего ключ `llm_*` уходил на `anymodel.org` (401).
13. **Настройка провайдеров из UI (§9)** — таблица `app_settings` (миграция
    `e1b7c4a92d05`), сервис `app/services/app_settings.py`, эндпоинты
    `GET /settings/providers`, `PUT /settings/providers/image-search`,
    `PUT /settings/providers/image-generation`, `POST /settings/providers/image-search/test`.
    Секреты шифруются тем же ключом Fernet, что и ключи моделей; наружу — только
    подсказка `…1234`. Адаптеры изображений читают настройки из БД, `.env` — fallback.
    Новый провайдер поиска — Pexels (`adapters/media/pexels.py`), права и автор
    сохраняются в результате; проверка ключа делает реальный запрос.
    Страница `/settings`: формы LLM-конфигов (создание, удаление, проверка соединения),
    поиска и генерации изображений.
14. **Настройка Telegram-бота и публикации из UI (§9, §6.11, §6.12)** —
    `PUT /settings/telegram`, `POST /settings/telegram/test` (getMe),
    `PUT /settings/publishing`, `POST /settings/publishing/test` (getMe + getChat).
    Токены бота и публикации хранятся в `app_settings` зашифрованными; ID владельца
    и канал нормализуются (`t.me/…` → `@…`). Backend, отдельный процесс бота и
    публикатор читают настройки БД → `.env`; без настроек прежний 503.
    Адаптеры кешируются по токену, поэтому смена токена в UI подхватывается без
    перезапуска контейнера.

> Отдельно: пароль в `docker-compose.yml` **не** был испорчен — `***` в моём предыдущем
> отчёте оказался маскировкой вывода инструмента. Файл содержал корректный
> `${POSTGRES_PASSWORD}`; правка не потребовалась.

---

## Блокеры, которые кодом не закрываются

| Блокер | Что нужно от владельца |
| --- | --- |
| `data/import/source/result.json` (2537 сообщений) | прислать файл — без него не выполняются §5, §5.5, §8, §17-E2E, §22-шаг 7 |
| `TELEGRAM_OWNER_USER_ID` | Telegram ID владельца (сейчас пусто → бот согласования не стартует, это намеренная защита §6.11) |
| Тестовый канал для публикации | канал + токен с правами публикации (`TELEGRAM_PUBLISH_*`) |
| LLM-провайдер | рабочий ключ; сейчас `llm_configured: false` в `/api/v1/settings/public` |
| старый AI-исполнитель как отдельный сервис (§3.1) | решение: ставить старый AI-исполнитель Agent на этот же VPS отдельным профилем и поднимать его API-сервер, либо зафиксировать, что ядром остаётся текущий агент |

---

## Приоритетный план (по §18)

1. ~~**Этап 4:** импорт архива~~ — выполнено (1377 сообщений, t.me/s-скрап).
2. ~~**§9:** 6 страниц UI + навигация~~ — выполнено 2026-12-18.
3. ~~**§7:** промпты ролей~~ — выполнено.
4. ~~**§6.2:** контент-план и пропорции~~ — выполнено 2026-12-18 (`/api/v1/content-plan` + UI).
5. ~~**§14:** rate limiting~~ — выполнено.
6. **§17:** E2E-сценарий — ручная публикация проверена (t.me/manustylist/3313);
   автоматический E2E с тестовым каналом — при отдельном разрешении.
7. ~~**§3.1:** старый AI-исполнитель отдельным сервисом~~ — старый AI-исполнитель API server включён (172.17.0.1:8642).

---

## Актуализация — 2026-12-18 (после аудита и этапов 0–10 AUDIT_AND_FIX.md)

**Ветка:** `master`; **коммиты этапов 1–10:** `96f0191`, `0f2c0ee`, `7850b72`,
`a8404c3`, `1300fa2`, `14a8852`, `8e5a402`, `e2d82e8`, `5c828b6`, `12bd818`,
плюс коммит этапа 10 (CI + этот раздел).

**Команды и результаты:**
- `cd backend && ruff check .` → `All checks passed!`
- `cd backend && python -m pytest -q` → **377 passed, 26 skipped**
  (встраиваемый PostgreSQL 18 + pgvector; пропущены тесты, требующие приватный
  архив `result.json` на 2537 сообщений)
- `cd frontend && npm run typecheck && npm run build` → ok (проверяется в Docker-сборке и в CI)
- CI: `.github/workflows/ci.yml` активен — push в `master`/`main` и pull request:
  backend (`ruff check`, `pytest`), frontend (`npm test`, `typecheck`, `build`);
  без секретов и вызовов Telegram API. Прогон 50288391815 на `0dfe1c5` — success

**Что исправлено по этапам:**

| Этап | Коммит | Что сделано |
| --- | --- | --- |
| 1 | `96f0191`, `0f2c0ee` | старый AI-исполнитель API server: реальный контракт `POST /v1/runs` (`input`/`instructions`, 202), `AdapterAuthError`, честные статусы health (`unauthorized`/`protocol_error`/`not_configured`), сетевые адреса (`extra_hosts: host-gateway`, маршрут `/p/manu`, старый AI-исполнитель API на `172.17.0.1:8642`) |
| 2 | `7850b72` | Единый runtime-источник настроек Telegram-публикации (`AppSettingsService`: БД → `.env`) для ручного API, Celery-воркера, health и `/settings/public` |
| 3 | `a8404c3` | `publishing_enabled` — guard в момент выполнения (`PublishingService.publish` + воркер), `report["skipped"]`, пост остаётся `SCHEDULED` |
| 4 | `1300fa2` | `/api/v1/telegram/status` и `/api/v1/publishing/status` закрыты `require_owner`; UI показывает карточки только OWNER |
| 5 | `14a8852` | Transactional outbox уведомлений модерации: `NotificationOutbox`, миграция `b4e6c2f8d1a3`, доставка `deliver-notification-outbox` в beat, retry и защита от устаревших событий |
| 6 | `8e5a402` | Rate limiting: login 10/мин на IP, AI-endpoints 30/мин на пользователя; Redis + in-process fallback с WARNING; доверенные прокси для `X-Forwarded-For`; `429` + `Retry-After` |
| 7 | `e2d82e8` | `POST /auth/logout` отзывает access-токен (`jti` в denylist до `exp`, Redis или in-process fallback) |
| 8 | `5c828b6` | Канонический источник промптов ролей — `prompts/<role>/system.md`; плоские дубли `prompts/*.md` удалены |
| 9 | `12bd818` | Документация Telegram-архива (`docs/TELEGRAM_ARCHIVE.md`), синтетический архив для тестов, `.gitignore` |
| 10 | этот коммит | CI GitHub Actions + актуализация GAP-ANALYSIS |

**Коммиты после этапа 10 (HEAD `46919d5`):** `d4181eb` (vitest-тесты фронтенда),
`d91ac51` (§9: 6 страниц UI), `aa44bdd` (§6.2: контент-план и пропорции),
`ab79a14` (§17: e2e-тест публикации), `7e3104a`/`46919d5` (workflow перенесён
в `docs/ci-workflow.yml` — у OAuth-токена нет scope `workflow`).

**Оставшиеся риски и ограничения:**
- 26 тестов пропущено: приватный архив Telegram Desktop (`data/import/source/result.json`,
  2537 сообщений) отсутствует в Git; на VPS лежит скрап `result.tme_scrape.json` (1377).
- Rate limiting при недоступном Redis переходит на in-process счётчик (в пределах
  процесса API) и пишет WARNING; при нескольких инстансах API лимиты раздельные.
- Denylist отозванных `jti` хранится в Redis до `exp` токена (60 мин по умолчанию);
  при недоступном Redis — in-process.
- Frontend: добавлены unit-тесты (vitest + jsdom, `npm test`).
- E2E-сценарий публикации в тестовый канал отдельным разрешением не выполнялся.

## Очередь модерации и logout: контроль после повторной проверки

Текущий CI подтверждён для `05b5922`: [успешный прогон](https://github.com/pavelblack63-lgtm/anu-ai/actions/runs/50288588334).
Упоминание переноса workflow в docs выше относится к промежуточному состоянию.

См. [закрытие замечаний и план приёмки](AUDIT_CLOSEOUT.md): защита от дублей,
долговечный logout и проверка отдельного тестового канала. Реальная сквозная
публикация в тестовый канал остаётся неподтверждённой.
