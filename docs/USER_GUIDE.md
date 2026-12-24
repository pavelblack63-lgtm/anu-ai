# USER GUIDE — MANU AI

**Адрес dashboard (локально):** http://127.0.0.1:3000
**API:** http://127.0.0.1:3000/api/v1 (через nginx) или http://127.0.0.1:8000/api/v1 напрямую
**Документация API:** http://127.0.0.1:8000/docs (Swagger UI, генерируется из OpenAPI)

---

## 1. Первый запуск

```bash
cd /opt/anu-ai
sudo docker compose up -d                 # backend, worker, beat, frontend, postgres, redis
sudo docker compose exec backend alembic upgrade head
```

Проверка:

```bash
curl -s http://127.0.0.1:8000/api/v1/health      # {"status":"ok","database":"ok"}
sudo docker compose ps                           # все сервисы healthy
```

Бот согласования вынесен в отдельный профиль — включается только после того,
как заданы `TELEGRAM_BOT_TOKEN` и `TELEGRAM_OWNER_USER_ID`:

```bash
sudo docker compose --profile bot up -d telegram_bot
```

## 2. Создание владельца (OWNER)

Согласовывать публикации может только пользователь с ролью OWNER.

```bash
cd /opt/anu-ai
sudo docker compose exec backend python -m app.scripts.create_owner
```

Скрипт берёт `OWNER_EMAIL`, `OWNER_PASSWORD`, `OWNER_DISPLAY_NAME`,
`OWNER_TELEGRAM_ID` из `.env`. Если пользователь уже существует — привязывает
к нему Telegram ID (повторный запуск безопасен).

## 3. Авторизация

- `AUTH_REQUIRED=false` — dashboard открыт без логина (режим разработки).
- `AUTH_REQUIRED=true` — включите перед публикацией наружу; тогда нужен вход
  через `POST /api/v1/auth/login` и JWT в заголовке `Authorization: Bearer …`.

## 4. Импорт Telegram-архива

1. Положите экспорт в `data/import/source/result.json`.
2. Запустите импорт:

```bash
curl -X POST http://127.0.0.1:8000/api/v1/import -H 'Content-Type: application/json' -d '{}'
```

3. Отчёт: `GET /api/v1/import/batches`, `GET /api/v1/import/batches/{id}/report`.

Повторный импорт того же файла идемпотентен (дедупликация по `telegram_message_id`).

## 5. Рабочий цикл публикации

1. **Идея** → `POST /api/v1/analysis/ideas/generate` (или вручную).
2. **Черновик** → `POST /api/v1/posts`.
3. **Правка** → `PUT /api/v1/posts/{id}` (создаёт новую неизменяемую версию).
4. **На согласование** → `POST /api/v1/posts/{id}/submit` (статус `IN_REVIEW`).
5. **Уведомление** → `POST /api/v1/telegram/notify/{id}` или кнопки в боте.
6. **Одобрение** → `POST /api/v1/posts/{id}/approve` (только OWNER) либо кнопка
   «Одобрить» в Telegram — фиксируются версия, hash, время и канал.
7. **Расписание** → `POST /api/v1/posts/{id}/schedule`, затем
   `POST /api/v1/posts/{id}/mark-scheduled` (статус `SCHEDULED`).
8. **Публикация** → `POST /api/v1/publishing/publish/{id}` вручную либо
   автоматически: beat раз в минуту запускает `publish_due_posts`.

Правила, которые нельзя обойти:

- без approval публикация невозможна (`DRAFT`, `REJECTED`, `CANCELLED` — запрещены);
- любое изменение текста, медиа, времени или канала **аннулирует** approval;
- повторный вызов публикации не создаёт второй пост (idempotency key);
- неопределённый ответ Telegram → `needs_review`, слепой повтор запрещён;
- согласовать может только OWNER, и только со своего Telegram ID.

## 6. Роли и доступ

| Роль | Права |
| --- | --- |
| OWNER | всё, включая approve/reject и публикацию |
| EDITOR | создание и правка публикаций |
| VIEWER | только чтение |

## 7. Модели и провайдеры (§10)

Два уровня настройки, приоритет — у базы данных:

1. **`.env`** (`LLM_BASE_URL`, `LLM_API_KEY`, `LLM_MODEL_TEXT`,
   `LLM_PRIMARY_MODEL`, `LLM_GENERATION_MODEL`, `LLM_RESEARCH_MODEL`,
   `LLM_CLASSIFICATION_MODEL`, `LLM_EMBEDDINGS_MODEL`, `LLM_VISION_MODEL`,
   `LLM_FACT_CHECK_MODEL`, либо `ANYMODEL_*`) — используется, когда нет конфига
   БД для назначения.
2. **`model_configs` через `/api/v1/models`** — перекрывает `.env` для своего
   назначения. Требует роли OWNER: ключи провайдеров — секреты.

```bash
# что реально используется по каждому назначению
curl -s http://127.0.0.1:8000/api/v1/models/purposes

# добавить конфиг (ключ шифруется, в ответ не попадает)
curl -X POST http://127.0.0.1:8000/api/v1/models \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"name":"openai-text","provider":"openai","model":"gpt-4o-mini",
       "purpose":"text","priority":1,"api_key":"sk-..."}'

# проверить соединение реальным запросом к провайдеру
curl -X POST http://127.0.0.1:8000/api/v1/models/$ID/test -H "Authorization: Bearer $TOKEN"

# цепочка fallback для назначения
curl -s http://127.0.0.1:8000/api/v1/models/resolve/text
```

Назначения (`purpose`): `primary`, `text`, `research`, `classification`,
`embeddings`, `vision`, `fact_check`. Внутри назначения `priority` 1…10 задаёт
порядок: используется первый рабочий конфиг, остальные — только при ошибке.

Ключи хранятся зашифрованными (Fernet, ключ выводится из `SECRET_KEY`).
Если `SECRET_KEY` пуст, сохранение ключей через API запрещено — работают только
ключи из окружения.

Включённый конфиг из БД **управляет реальными вызовами**: приложение берёт из него
`base_url`, модель, ключ и таймаут; `.env` используется как fallback, когда в БД
ничего не настроено. Если DB-конфиг существует, но ключ отсутствует или
не расшифровывается, вызов не выполняется; ключ из ENV можно использовать только
для совпадающего HTTP(S) endpoint и типа провайдера. Сохранённый ключ не
переносится при изменении endpoint: необходимо явно указать новый ключ.
Для боевых ключей достаточно завести конфиг с `purpose=text` (и отдельно
`purpose=embeddings` для RAG). Эти назначения не делят ключи и endpoint.
Текущий прямой текстовый/embedding-адаптер поддерживает OpenAI-compatible API;
для нативных Anthropic/Gemini требуется отдельный совместимый шлюз.

Telegram-бот согласования и публикация настраиваются там же, в карточках
«Telegram-бот согласования» и «Публикация в Telegram»:

- **токен бота** — из @BotFather (бот согласования); кнопка «Проверить бота»
  вызывает getMe и показывает @username;
- **Telegram ID владельца** — без него согласование запрещено (§6.11); узнать
  можно у @userinfobot; кнопка «Проверить бота» подхватывает @username сама;
- **Dashboard URL** — ссылка в приветствии `/start`;
- **токен публикации и канал** — отдельный бот с правами канала; канал можно
  вставить как `@manustylist`, `t.me/manustylist` или числовой id `-100…`.
  Кнопка «Проверить канал» делает getMe и getChat: видно, что бот существует
  и имеет доступ к каналу.

Сохранённые настройки сразу использует backend. Отдельный процесс бота
(`docker compose --profile bot up -d telegram_bot`) читает те же значения из БД,
но его нужно перезапустить, чтобы он подхватил новые.

Провайдеры изображений (поиск и генерация) настраиваются на странице
**Настройки → AI-провайдеры**: выберите провайдера (для поиска — Pexels),
вставьте ключ и нажмите «Сохранить». Кнопка «Проверить ключ» делает реальный
запрос к провайдеру и показывает результат. Значения хранятся в таблице
`app_settings`, ключи — зашифрованными; `.env` используется как fallback.

Те же настройки доступны по API:

```bash
curl -s http://127.0.0.1:8000/api/v1/settings/providers            # статус без секретов
curl -s -X PUT http://127.0.0.1:8000/api/v1/settings/providers/image-search \
  -H "Authorization: Bearer <JWT>" -H 'Content-Type: application/json' \
  -d '{"provider": "pexels", "api_key": "<ключ>"}'
curl -s -X POST http://127.0.0.1:8000/api/v1/settings/providers/image-search/test \
  -H "Authorization: Bearer <JWT>"
```

Журнал вызовов и затраты:

```bash
curl -s "http://127.0.0.1:8000/api/v1/models/calls?limit=20"      # вызовы, токены, стоимость
curl -s "http://127.0.0.1:8000/api/v1/models/calls?status=error"  # только ошибки
curl -s "http://127.0.0.1:8000/api/v1/models/usage?days=30"       # сводка за период
```

Стоимость считается только по ценам из конфига (`input_cost_per_1k`,
`output_cost_per_1k`). Если цен нет или провайдер не вернул токены, поле
`total_cost` остаётся `null` — догадки не подставляются.

Проверить, что провайдер виден:

```bash
curl -s http://127.0.0.1:8000/api/v1/settings/public
# "llm_configured": true
```

## 8. Обслуживание

```bash
sudo docker compose logs -f backend worker beat    # логи
sudo docker compose restart backend                # перезапуск
sudo docker compose down                           # остановка (данные в volume pgdata)
sudo bash infra/scripts/backup.sh                  # резервная копия
sudo bash infra/scripts/healthcheck.sh             # проверка сервисов
```

## 9. Частые проблемы

| Симптом | Причина | Решение |
| --- | --- | --- |
| `Input should be a valid integer` при старте | пустые `TELEGRAM_OWNER_USER_ID` / `OWNER_TELEGRAM_ID` в `.env` | закомментировать строку или задать ID |
| `{"detail":"Требуется аутентификация"}` | `AUTH_REQUIRED=true` без токена | войти через `/auth/login` |
| 503 при публикации | не заданы `TELEGRAM_PUBLISH_TOKEN` / `TELEGRAM_PUBLISH_CHANNEL` | заполнить `.env`, перезапустить backend |
| Бот не отвечает | не задан `TELEGRAM_OWNER_USER_ID` (защита §6.11) | задать ID и запустить профиль `bot` |
| 409 «результат предыдущей отправки неизвестен» | Telegram ответил неопределённо | сверить пост в канале, затем `POST /api/v1/publishing/jobs/{id}/resolve` |

## Проверка фактов перед согласованием

В карточке публикации откройте «Проверка фактов». Проверка относится к конкретной
версии текста. Укажите проверенные URL (либо вручную проверенные прикреплённые
утверждения из «Исследований»), напишите результат и подтвердите ручную проверку.
Для текста без проверяемых утверждений поставьте отдельную отметку и обоснуйте
решение. Если есть ошибка или недостаточно данных — заблокируйте версию.

Кнопка «Запросить рекомендации AI» использует Fact Checker через настроенный
Hermes. AI может выявить потенциальную ошибку и заблокировать версию для сверки,
но не может выдать автоматический PASS. Недоступность AI не мешает провести
реальную ручную проверку. Ссылка сама по себе не подтверждает содержание,
ответственность за сверку лежит на редакторе.

По умолчанию `FACT_CHECK_REQUIRED=true`: непроверенную версию нельзя одобрить
или опубликовать. Изменение текста или прикреплённых фактов/источников требует
новой проверки. При изменении результата уже согласованной версии прежнее
согласование отменяется: нужно отправить на согласование снова. Исторические
версии не получают выдуманного результата при миграции. Даже при отключении
обязательной проверки явно заблокированную версию отправить нельзя.
