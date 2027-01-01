# Этап 9 — Publishing Engine

Реализован единственный кодовый путь публикации в Telegram. Без токена
публикации (B3) живых отправок нет: сервис отвечает 503, а все инварианты
проверены на mock-транспорте.

## 1. Что реализовано

| Компонент | Файл | Назначение |
|-----------|------|-----------|
| `TelegramPublisher` (Protocol) | `app/adapters/telegram/publisher.py` | контракт публикации |
| `HttpTelegramPublisher` | `app/adapters/telegram/http_publisher.py` | sendMessage / sendPhoto / sendMediaGroup |
| `PublishingService` | `app/services/publishing.py` | единственный путь публикации |
| `PublishJob` | `app/domain/models.py` | задача, идемпотентность, состояние |
| API | `app/api/routes/publishing.py` | публикация, задачи, ручная сверка |
| Миграция | `c8df29f34258_publish_jobs.py` | таблица `publish_jobs` |
| UI | `frontend/src/pages/Posts.tsx`, `Settings.tsx` | кнопка «Опубликовать», статус |

## 2. Порядок публикации

`POST /api/v1/publishing/posts/{post_id}` (OWNER):

1. `PostService.assert_publishable`:
   * статус `APPROVED` или `SCHEDULED`;
   * есть активный approval;
   * `content_hash` пересчитывается из полей версии и должен совпасть
     с сохранённым и согласованным (защита от порчи БД в обход API);
   * канал и запланированное время не изменились.
2. Проверка каждого медиа через `MediaLibraryService.usage_decision`:
   * права `owned`/`clear` и файл в хранилище;
   * иначе публикация блокируется (fail-closed).
3. `PublishJob` с уникальностью `(post_id, content_hash)`.
4. `post.status = PUBLISHING`, commit (намерение зафиксировано до сети).
5. Отправка в Telegram со `content` и `telegram_entities` (или фото/альбом).
6. Результат:
   * успех → `PUBLISHED`, сохранены `message_id` и ответ API;
   * 4xx → `job.failed`, пост возвращается в `APPROVED` (повтор безопасен);
   * таймаут/5xx/обрыв, а также успешный ответ без `message_id` →
     `job.needs_review`, пост остаётся `PUBLISHING`, слепой повтор запрещён;
   * ручная сверка — `POST /publishing/jobs/{id}/resolve`.

## 3. Идемпотентность и дубли

* Уникальный индекс `(post_id, content_hash)` — вторая задача для той же
  версии не создаётся.
* Повтор при `published` возвращает существующую задачу, Telegram не
  вызывается.
* При `sending`/`needs_review` повтор блокируется (409): результат
  предыдущей отправки неизвестен.
* При `failed` повтор использует ту же задачу (`attempt += 1`), не создавая
  новую.
* Параллельные запросы защищены уникальным индексом (IntegrityError → 409).

## 4. Неопределённый результат

Telegram Bot API не поддерживает idempotency key для sendMessage, поэтому
безопасность строится на состоянии задачи и запрете слепого повтора.
`needs_review` требует решения владельца:

```
POST /api/v1/publishing/jobs/{job_id}/resolve
{"outcome": "published", "telegram_message_id": 123, "note": "Проверено"}
```

* `published` → пост `PUBLISHED`, сохраняется message_id;
* `failed` → пост `APPROVED`, можно повторить осознанно.

## 5. API

| Метод | Путь | Доступ |
|-------|------|--------|
| GET | `/api/v1/publishing/status` | авторизованные |
| POST | `/api/v1/publishing/posts/{post_id}` | OWNER |
| GET | `/api/v1/publishing/jobs` | авторизованные |
| GET | `/api/v1/publishing/jobs/{job_id}` | авторизованные |
| POST | `/api/v1/publishing/jobs/{job_id}/resolve` | OWNER |

Коды: 200 — успех/идемпотентный повтор/needs_review (смотреть `status`);
409 — публикация запрещена; 502 — определённый отказ Telegram;
503 — не настроен токен/канал; 401/403 — доступ.

## 6. Токены и изоляция

* Токен публикации (`TELEGRAM_PUBLISH_TOKEN`) — отдельный от approval-бота.
  Текущие боты: approval `@manu_stylist_bot`, publish `@manu_editor_bot`.
  в `deps.get_telegram_publisher` и используется только `PublishingService`.
* Токен не попадает в тексты ошибок и API.

## 7. Настройка при появлении токена

```dotenv
TELEGRAM_PUBLISH_TOKEN=...        # бот-админ канала с правом Post Messages
TELEGRAM_PUBLISH_CHANNEL=@manustylist   # или числовой id
PUBLISHING_ENABLED=true
```

Тестовый канал рекомендуется первым; production — после проверки.

Текущая локальная конфигурация: publish-бот `@manu_editor_bot`, приватный
тестовый канал «Работа». Права администратора и `can_post_messages=true`
подтверждены; `PUBLISHING_ENABLED=true`, `/publishing/status` →
`configured=true`. Канал `@manustylist` для публикации пока не включён:
бот там не администратор.

### Live-тест

2026-11-25 пост «Капсула на осень» опубликован в приватный тестовый канал
«Работа» через `POST /publishing/posts/{id}`: `publish-check` вернул
`allowed=true`, approval и `content_hash` совпали непосредственно перед
отправкой, Telegram вернул `message_id=209`, `chat.type=channel`.
`PublishJob.status=published`, пост → `PUBLISHED`, аудит
`publish_published` записан. В `@manustylist` публикаций не было.

## 8. Тестирование

* `tests/test_publisher_adapter.py` — MockTransport: sendMessage с entities,
  sendPhoto multipart, sendMediaGroup attach://, лимиты 4096/1024,
  4xx → AdapterResponseError, 5xx → AdapterUncertain, таймаут; токен не
  утекает.
* `tests/test_publishing_service.py` — успешная публикация, идемпотентный
  повтор (publisher вызван один раз), DRAFT/изменённая версия блокируются,
  таймаут → needs_review + запрет повтора + ручная сверка, определённый
  отказ → retry по той же задаче, медиа без прав блокируется, медиа с
  правами передаётся публикатору, 503 без токена, 403/401 для API.
* `tests/test_posts.py` — пересчёт `content_hash` из полей версии:
  порча содержимого в обход API блокирует публикацию.
* `tests/test_publisher_adapter.py` — успешный ответ без `message_id` и
  пустой ответ альбома → `AdapterUncertain`, а не определённый отказ.

Итог: **185 passed** (164 этапов 2–8 + 21 этапа 9), ruff/format — чисто,
`alembic check` — чисто. Frontend: `npm run build` успешно.
После повторной ревизии — **192 passed** (см. `docs/10-ANALYTICS-OPS.md`).

## 9. Ограничения и следующий шаг

* Живая публикация проверена в приватном тестовом канале; публикация в
  `@manustylist` ещё не выполнялась (publish-бот не админ канала).
* Альбомы: 2–10 фото; видео/документы в публикации пока не поддерживаются.
* Подпись к медиа ограничена 1024 символами (лимит Telegram).
* Нет автоматического планировщика: публикация запускается вручную
  (Celery/beat — при появлении Redis, B2).
* Этап 10: мониторинг, метрики публикаций, backup/restore, аудит
  публикаций и эксплуатационная документация.

Редакционные задачи выполняет Codex. Текущая конфигурация описана в ADR-007 и инструкции для службы Codex.
