# Telegram-архив канала @manustylist

## Назначение

Архив — источник знаний о канале: импорт истории, аналитика, Brand Voice, RAG.
Это **приватные данные канала** — они не хранятся в Git (см. `.gitignore`).

## Ожидаемый файл

| Параметр | Значение |
| --- | --- |
| Путь в репозитории | `data/import/source/result.json` |
| Путь внутри контейнера `backend` | `/app/data/import/source/result.json` (volume `./data:/app/data`) |
| Формат | JSON-экспорт Telegram Desktop (`result.json` из `ChatExport_*`) |
| Корень | `{"name": str, "type": "public_channel", "id": int, "messages": [...]}` |
| Сообщение | `id`, `date` (ISO), опционально `date_unixtime`, `text`/`text_entities`, медиа-поля |
| Валидация | Pydantic-схемы `backend/app/schemas/telegram.py` (`TelegramExport`, `TelegramMessage`) |

`text` допускается строкой или смешанным списком строк/сегментов (`{"type","text"}`) —
это реальная особенность экспорта Telegram Desktop.

## Как получить

1. **Telegram Desktop** → «Экспорт истории чата» → формат **JSON** — файл `result.json`.
2. **Публичный канал без файла экспорта** — скрапинг веб-версии
   `https://t.me/s/<username>` (пагинация `?before=<id>`) с сохранением результата
   в том же формате `result.json`.
   Ограничение: удалённые посты и альбомы недоступны.
   В текущей инсталляции так получен `data/import/source/result.tme_scrape.json`
   (1377 сообщений, 2020-04 → 2026-12).

Даты: `date` — ISO без зоны (UTC), `date_unixtime` — Unix timestamp.

## Импорт

Путь к файлу указывается **явно** (дефолтный путь внутри контейнера резолвится иначе):

```bash
# запросы к /api/v1/import требуют авторизованного пользователя (AUTH_REQUIRED=true)
curl -X POST "http://127.0.0.1:8000/api/v1/import?path=/app/data/import/source/result.json" \
     -H "Authorization: Bearer $JWT"

# если рядом с экспортом лежат медиафайлы:
curl -X POST "http://127.0.0.1:8000/api/v1/import?path=/app/data/import/source/result.json&media_root=/app/data/import/source" \
     -H "Authorization: Bearer $JWT"
```

Ответ — `ImportBatch` (`id`, `status`, `total_messages`, `imported_messages`,
`skipped_duplicates`, `error_count`, `error`).
История: `GET /api/v1/import/batches`, отчёт: `GET /api/v1/import/batches/{id}/report`.

**Идемпотентность:** уникальность `(channel_id, telegram_message_id)` —
повторный запуск не создаёт дубликатов, повторы учитываются в `skipped_duplicates`.

## Поведение при отсутствии или ошибке файла

| Ситуация | Ответ API |
| --- | --- |
| файл не найден | `400`, `detail: "Файл не найден: <путь>"` |
| некорректный JSON | `400`, `detail: "Некорректный JSON: ..."` |
| неверная структура | `400`, `detail: "Некорректная структура архива: ..."` |
| файл больше `IMPORT_MAX_FILE_BYTES` | `413` |

## Хранение и Git

* `data/import/source/*` исключён из Git (кроме `.gitkeep`) — приватные выгрузки
  и результат скрапинга в репозиторий не попадают.
* Резервное копирование каталога `data/` — см. `docs/DEPLOYMENT.md`.
* В тестах используется синтетический архив
  `backend/tests/fixtures/sample_export.json` (не приватные данные).
