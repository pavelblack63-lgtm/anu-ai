# Этап 7 — Публикации, версии и approval-ядро

Реализовано ядро редакционного процесса: неизменяемые версии публикаций,
`content_hash`, согласование только OWNER, автоматическая инвалидация
approval и проверка перед публикацией. Публикация в Telegram (Этап 9) и
Telegram-бот согласования (Этап 8) ещё не подключены — это осознанная
граница этапа.

## 1. Что реализовано

| Компонент | Файл | Назначение |
|-----------|------|-----------|
| `Post` | `app/domain/models.py` | публикация, статус, канал, время |
| `PostVersion` | `app/domain/models.py` | неизменяемая версия + `content_hash` |
| `Approval` | `app/domain/models.py` | согласование версии OWNER'ом |
| `PostService` | `app/services/posts.py` | жизненный цикл и инварианты |
| API | `app/api/routes/posts.py` | создание, версии, submit/approve/reject, schedule, publish-check |
| Календарь API | `app/api/routes/calendar.py` | публикации по диапазону дат |
| Миграция | `alembic/versions/652dd2ac6ba2_posts_versions_approvals.py` | таблицы и частичный уникальный индекс |
| UI | `frontend/src/pages/Posts.tsx`, `Calendar.tsx` | черновики, действия, проверка, календарь |

## 2. Модель данных

* `posts` — публикация: канал, рубрика/сегмент, заголовок, статус,
  `scheduled_at`, автор.
* `post_versions` — версия: номер, заголовок, текст, Telegram entities,
  `editor_doc` (JSON TipTap для повторного редактирования), `media_ids`,
  `content_hash`, автор, дата. **Не обновляется** — только вставка новой
  версии.
* `approvals` — согласование: версия, OWNER, `content_hash`, канал,
  `scheduled_at`, статус `active|invalidated`, причина инвалидации.
  Частичный уникальный индекс гарантирует не более одного активного
  согласования на публикацию.

`content_hash` = SHA-256 канонического JSON:
`{title, content, entities, sorted(media_ids)}`. Канал и время хранятся в
`Approval` отдельно и сверяются при проверке. `editor_doc` — артефакт
редактирования и в хэш не входит: approval привязан к видимому контенту,
entities и медиа.

## 3. Инварианты (§6.10, §17)

| Правило | Реализация |
|---------|-----------|
| Версии неизменяемы | `update_content` создаёт новую версию; старые не меняются |
| Правка сбрасывает approval | `update_content` инвалидирует активное согласование |
| Смена медиа сбрасывает approval | медиа входят в `content_hash` |
| Смена времени сбрасывает approval | `set_schedule` инвалидирует и возвращает `DRAFT` |
| Смена канала сбрасывает approval | проверка `approval.channel_id == post.channel_id` |
| Согласует только OWNER | `PostService.approve` + `require_owner` |
| DRAFT/REJECTED/CANCELLED нельзя публиковать | `assert_publishable` |
| APPROVED с другим hash нельзя публиковать | сравнение `approval.content_hash` с версией |
| Нет активного approval — нельзя | `assert_publishable` |
| Время/канал не совпали — нельзя | сравнение с зафиксированными значениями |

`assert_publishable()` — единственная точка, которую будет вызывать
Publishing Engine (Этап 9) непосредственно перед отправкой.

## 4. API

| Метод | Путь | Назначение |
|-------|------|-----------|
| POST | `/api/v1/posts` | создать черновик (v1) |
| GET | `/api/v1/posts` | список (фильтры channel/status) |
| GET | `/api/v1/posts/{id}` | публикация + текущая версия + approval |
| PUT | `/api/v1/posts/{id}` | новая версия, approval сбрасывается |
| POST | `/api/v1/posts/{id}/submit` | DRAFT → IN_REVIEW |
| POST | `/api/v1/posts/{id}/approve` | OWNER: IN_REVIEW → APPROVED → SCHEDULED (если есть время или включён автослот) |
| POST | `/api/v1/posts/{id}/reject` | OWNER: IN_REVIEW → REJECTED |
| POST | `/api/v1/posts/{id}/schedule` | задать/перенести время (сброс approval) |
| POST | `/api/v1/posts/{id}/mark-scheduled` | APPROVED → SCHEDULED без смены данных |
| POST | `/api/v1/posts/{id}/cancel` | отмена (approval сбрасывается) |
| GET | `/api/v1/posts/{id}/versions` | история версий |
| GET | `/api/v1/posts/{id}/publish-check` | `allowed` + причина |
| POST | `/api/v1/posts/{id}/revision` | OWNER/EDITOR: IN_REVIEW → REVISION (см. `11-REVISION-WORKFLOW.md`) |
| POST | `/api/v1/posts/{id}/rework` | OWNER/EDITOR: AI-доработка → vN+1 → IN_REVIEW |
| GET | `/api/v1/posts/{id}/revisions` | история запросов доработки |
| GET | `/api/v1/calendar?date_from&date_to` | публикации по времени |

Коды: 404 — не найдено; 409 — недопустимый статус/публикация заблокирована;
403 — не OWNER.

## 5. UI

* «Публикации»: TipTap-редактор (жирный, курсив, подчёркивание,
  зачёркивание, код, заголовки, списки, цитата, ссылки, undo/redo),
  живой предпросмотр в стиле Telegram, создание черновика, список,
  submit/approve/reject/cancel, publish-check с причиной, сравнение версий
  (построчный diff + hash) и отображение номера версии.
* «Календарь»: месячная сетка, навигация по месяцам, drag-and-drop
  публикации на другой день. Перенос вызывает `/posts/{id}/schedule`,
  backend аннулирует согласование и возвращает DRAFT — UI сообщает об этом.
* TipTap и календарь вынесены в отдельные lazy-чанки (основной бандл не
  раздувается редактором).
* Кнопки approve/reject показываются только роли OWNER (backend всё равно
  проверяет роль независимо от UI).

Предпросмотр Telegram приближен к реальному отображению (шрифт, ссылки,
цитаты, списки), но не является пиксельно точной копией клиента.

## 6. Тестирование

`tests/test_posts.py` — 15 тестов:

* DRAFT не публикуется; OWNER-одобрение делает публикацию допустимой;
* EDITOR не может одобрить;
* правка текста/медиа создаёт новую версию и сбрасывает approval;
* перенос времени сбрасывает approval;
* `mark_scheduled` работает только без смены времени;
* подмена `content_hash` блокирует публикацию;
* отмена блокирует публикацию;
* версии неизменяемы (v1 сохраняется после правки);
* `editor_doc` сохраняется, но не влияет на approval-hash;
* API-сценарий: create → submit → approve → publish-check → edit → blocked;
* календарь содержит запланированную публикацию.

Итог: **147 passed** (131 этапов 2–6 + 16 этапа 7), ruff/format — чисто,
`alembic check` — чисто. Frontend: `npm run build` успешно; визуально
проверены TipTap, предпросмотр, diff версий и drag-and-drop календаря.

## 7. Ограничения и следующий шаг

* Публикация в Telegram не выполняется — Этап 9.
* Telegram-бот согласования и уведомления — Этап 8 (нужен токен, B3).
* Предпросмотр Telegram приближённый, не пиксельно точный.
* Медиа-альбомы, подписи и лимиты Telegram — при реализации Publishing Engine.
* Сравнение версий — построчное; подсветка на уровне слов не реализована.
