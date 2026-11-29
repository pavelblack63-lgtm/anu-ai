# Этап 6 — Медиа / Image Engine (подготовка почвы)

Этап реализован **без внешних image API** (ключей нет). Подготовлена вся
основа: модель медиатеки, локальное хранилище, жёсткий контроль прав и
провайдер-агностичные контракты поиска/генерации. Без провайдера сервис
честно отвечает 503 — никаких демонстрационных картинок.

## 1. Что реализовано

| Компонент | Файл | Назначение |
|-----------|------|-----------|
| Поля медиатеки | `app/domain/models.py` (`MediaAsset`) | источник, провайдер, промпт, автор, лицензия, права, локальный путь |
| Политика прав | `app/domain/media_rights.py` | fail-closed проверка допустимости использования |
| Хранилище (Protocol) | `app/adapters/storage/base.py` | контракт сохранения |
| Локальное хранилище | `app/adapters/storage/local.py` | контент-адресация по SHA-256, дедуп, лимит размера, MIME |
| Провайдеры изображений (Protocol) | `app/adapters/media/base.py` | `ImageSearchProvider`, `ImageGenerationProvider` |
| Сервис медиатеки | `app/services/media_library.py` | ингест, права, usage-check, регистрация генерации |
| REST API | `app/api/routes/media.py` | медиатека, права, поиск, генерация |
| Схемы | `app/schemas/media.py` | контракты ответов |
| Миграция | `alembic/versions/af1bfb717973_media_library_fields.py` | новые поля `media_assets` |

## 2. Права: жёсткое правило (§6.7)

`can_use_in_publication(rights_status, has_file)`:

| Статус | Файл есть | Публикация |
|--------|-----------|-----------|
| `owned` | да | разрешена |
| `clear` | да | разрешена (нужна лицензия) |
| `unclear` или `NULL` | да | **запрещена** |
| `blocked` | да | **запрещена** |
| любой | нет | **запрещена** |

Импортированные из Telegram фото получают `rights_status = NULL` → запрет,
пока владелец явно не подтвердит права. Сгенерированные изображения тоже
создаются со статусом `unclear` → запрет до подтверждения. Статус `clear`
без `license_name`/`license_url` отклоняется (422).

Проверка используется только через `MediaLibraryService.usage_decision`;
Publishing Engine (Этап 9) обязан вызывать её перед отправкой.

## 3. Хранилище

`LocalStorageAdapter`:

* путь строится из SHA-256 (`<root>/ab/<sha>.jpg`) — имя пользователя в путь
  не попадает, path traversal невозможен;
* одинаковые файлы хранятся один раз (дедупликация);
* проверяются размер (`MEDIA_MAX_FILE_BYTES`, по умолчанию 20 МБ) и MIME
  (`MEDIA_ALLOWED_MIME`);
* запись идёт во временный файл с последующим `os.replace` (атомарно);
* `resolve()` запрещает выход за корень хранилища.

Ограничение: MIME определяется по расширению/переданному типу, без проверки
магических байтов. Для ужесточения нужен `python-magic` — задача Этапа 9/10
(или сразу при подключении загрузок).

## 4. Провайдеры изображений

Определены протоколы:

```python
class ImageSearchProvider(Protocol):
    provider_name: str
    async def search(query, *, limit, orientation) -> list[ImageSearchResult]: ...

class ImageGenerationProvider(Protocol):
    provider_name: str
    async def generate(prompt, *, width, height) -> GeneratedImage: ...
```

Конкретных реализаций нет: API и ключи не подтверждены. `get_image_search_provider`
и `get_image_generation_provider` возвращают `None`, поэтому:

* `POST /api/v1/media/search` → 503 «Провайдер поиска изображений не настроен»;
* `POST /api/v1/media/generate` → 503 «Провайдер генерации изображений не настроен».

Это осознанный fail-closed, а не заглушка с фейковыми картинками. Когда
появится подтверждённый провайдер, реализация добавляется в
`app/adapters/media/` и подключается в `deps.py`; контракты и API не меняются.

## 5. API

| Метод | Путь | Назначение |
|-------|------|-----------|
| GET | `/api/v1/media` | список медиатеки (фильтры kind/rights_status/source_type) |
| GET | `/api/v1/media/{id}` | карточка |
| POST | `/api/v1/media/{id}/ingest` | скопировать файл из Telegram-экспорта в хранилище |
| PATCH | `/api/v1/media/{id}/rights` | подтвердить/изменить права |
| POST | `/api/v1/media/{id}/usage-check` | можно ли использовать в публикации |
| POST | `/api/v1/media/search` | поиск у провайдера (503 без провайдера) |
| POST | `/api/v1/media/generate` | генерация (503 без провайдера) |

Ингест выполняется явно для выбранного медиа (не копирует 262 МБ всего
экспорта). `export_root` можно передать параметром или задать
`MEDIA_EXPORT_ROOT`.

## 6. Настройка

```dotenv
MEDIA_ROOT=            # пусто → <корень проекта>/data/media
MEDIA_EXPORT_ROOT=     # каталог оригинального Telegram-экспорта
MEDIA_MAX_FILE_BYTES=20971520
MEDIA_ALLOWED_MIME=image/jpeg,image/png,image/webp,image/gif

# Провайдеры (пока пусто)
IMAGE_SEARCH_PROVIDER=
IMAGE_SEARCH_API_KEY=
IMAGE_GENERATION_PROVIDER=
IMAGE_GENERATION_API_KEY=
IMAGE_GENERATION_BASE_URL=
```

## 7. Тестирование

26 новых тестов:

* `tests/test_media_storage.py` — контент-адресация, дедуп, SHA-256, MIME,
  размер, пустой файл, path traversal, удаление;
* `tests/test_media_service.py` — ингест из экспорта, дедупликация файлов,
  `not_exported`, отсутствие `export_root`, traversal, fail-closed права,
  регистрация генерации, фильтры списка;
* `tests/test_media_api.py` — ингест → права → usage-check, 422 на `clear`
  без лицензии, 503 без провайдеров, поиск/генерация с fake-провайдерами,
  генерация с `rights_status=unclear` и последующим подтверждением, 404.

Итог: **115 passed** (89 этапов 3–5 + 26 этапа 6), `ruff check` и
`ruff format --check` — чисто.

Smoke на реальном uvicorn и реальном фото экспорта:

```
ingest: 200 copied, sha256=c3cb71…, local_path=c3/c3cb71….jpg
usage before rights: allowed=False («Статус прав не указан»)
clear без лицензии: 422
clear с лицензией: 200 → usage allowed=True
search/generate: 503 (провайдеры не настроены)
```

Тестовое подтверждение прав после проверки сброшено — в dev-БД не осталось
фиктивного approval.

## 8. Ограничения и следующий шаг

* Реальных image API нет: поиск/генерация возвращают 503 до подключения
  провайдера и ключей.
* MIME проверяется по расширению, без магических байтов.
* Привязка медиа к публикации и запрет публикации без usage-check —
  Этап 7/9 (редактор/публикация).
* Результаты поиска не импортируются автоматически: права неизвестны,
  решение принимает владелец.

Следующий этап — **Этап 7: редактор публикаций и контент-календарь**
(backend-модели версий/approval-совместимые статусы, предпросмотр Telegram,
календарь) либо **Этап 2: frontend foundation** для визуального Dashboard.
