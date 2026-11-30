# API — MANU AI

Источник: автоматическая генерация из `GET /openapi.json` запущенного backend.
Всего путей: **94**, операций: **116**, групп: **21**.

Базовый префикс: `/api/v1`. Авторизация: `Authorization: Bearer <JWT>` (когда `AUTH_REQUIRED=true`).

| Группа | Операций |
| --- | --- |
| `/agents` | 2 |
| `/analysis` | 23 |
| `/analytics` | 1 |
| `/audit` | 1 |
| `/auth` | 3 |
| `/calendar` | 1 |
| `/channels` | 3 |
| `/dashboard` | 1 |
| `/health` | 4 |
| `/hermes` | 2 |
| `/import` | 4 |
| `/knowledge` | 3 |
| `/media` | 7 |
| `/messages` | 3 |
| `/models` | 10 |
| `/posts` | 12 |
| `/publishing` | 5 |
| `/research` | 14 |
| `/settings` | 9 |
| `/telegram` | 5 |
| `/users` | 3 |

## /api/v1/agents

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/agents/roles` | Роли MANU AI |
| POST | `/api/v1/agents/run` | Выполнить AI-задачу |

## /api/v1/analysis

| Метод | Путь | Описание |
| --- | --- | --- |
| POST | `/api/v1/analysis/bootstrap` | Создать базовые рубрики и сегменты |
| GET | `/api/v1/analysis/brand-voice` | Текущий Brand Voice Profile |
| POST | `/api/v1/analysis/brand-voice` | Построить Brand Voice Profile |
| POST | `/api/v1/analysis/classify` | Классифицировать сообщения канала |
| POST | `/api/v1/analysis/classify-llm` | Классифицировать сообщения через AI-модель |
| GET | `/api/v1/analysis/ideas` | Список идей контента |
| POST | `/api/v1/analysis/ideas` | Создать идею контента |
| POST | `/api/v1/analysis/ideas/generate` | Сгенерировать идеи контента |
| DELETE | `/api/v1/analysis/ideas/{idea_id}` | Удалить идею контента |
| GET | `/api/v1/analysis/ideas/{idea_id}` | Идея контента |
| PUT | `/api/v1/analysis/ideas/{idea_id}` | Обновить идею контента |
| GET | `/api/v1/analysis/report` | Отчёт анализа канала |
| GET | `/api/v1/analysis/rubrics` | Список рубрик |
| POST | `/api/v1/analysis/rubrics` | Создать рубрику |
| DELETE | `/api/v1/analysis/rubrics/{rubric_id}` | Архивировать/удалить рубрику |
| GET | `/api/v1/analysis/rubrics/{rubric_id}` | Рубрика |
| PUT | `/api/v1/analysis/rubrics/{rubric_id}` | Обновить рубрику |
| GET | `/api/v1/analysis/segments` | Список сегментов аудитории |
| POST | `/api/v1/analysis/segments` | Создать сегмент аудитории |
| DELETE | `/api/v1/analysis/segments/{segment_id}` | Удалить сегмент |
| GET | `/api/v1/analysis/segments/{segment_id}` | Сегмент аудитории |
| PUT | `/api/v1/analysis/segments/{segment_id}` | Обновить сегмент |
| GET | `/api/v1/analysis/themes` | Тематические метки сообщений |

## /api/v1/analytics

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/analytics/overview` | Сводная аналитика |

## /api/v1/audit

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/audit` | Журнал действий |

## /api/v1/auth

| Метод | Путь | Описание |
| --- | --- | --- |
| POST | `/api/v1/auth/login` | Вход |
| POST | `/api/v1/auth/logout` | Выход |
| GET | `/api/v1/auth/me` | Текущий пользователь |

## /api/v1/calendar

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/calendar` | Календарь публикаций |

## /api/v1/channels

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/channels` | Список каналов |
| GET | `/api/v1/channels/{channel_id}` | Канал |
| GET | `/api/v1/channels/{channel_id}/stats` | Статистика канала |

## /api/v1/dashboard

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/dashboard/summary` | Сводка |

## /api/v1/health

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/health` | Health check |
| GET | `/api/v1/health/detailed` | Расширенный мониторинг |
| GET | `/api/v1/health/live` | Liveness probe |
| GET | `/api/v1/health/ready` | Readiness probe |

## /api/v1/hermes

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/hermes/capabilities` | Возможности установленной версии Hermes |
| GET | `/api/v1/hermes/health` | Состояние Hermes |

## /api/v1/import

| Метод | Путь | Описание |
| --- | --- | --- |
| POST | `/api/v1/import` | Импорт архива |
| GET | `/api/v1/import/batches` | Запуски импорта |
| GET | `/api/v1/import/batches/{batch_id}` | Запуск импорта |
| GET | `/api/v1/import/batches/{batch_id}/report` | Отчёт импорта |

## /api/v1/knowledge

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/knowledge/documents` | Список документов базы знаний |
| POST | `/api/v1/knowledge/documents` | Добавить документ в базу знаний |
| POST | `/api/v1/knowledge/search` | Поиск по базе знаний |

## /api/v1/media

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/media` | Список медиатеки |
| POST | `/api/v1/media/generate` | Сгенерировать изображение |
| POST | `/api/v1/media/search` | Поиск изображений у провайдера |
| GET | `/api/v1/media/{asset_id}` | Карточка медиа |
| POST | `/api/v1/media/{asset_id}/ingest` | Скопировать медиа из экспорта в хранилище |
| PATCH | `/api/v1/media/{asset_id}/rights` | Подтвердить/изменить права на медиа |
| POST | `/api/v1/media/{asset_id}/usage-check` | Можно ли использовать медиа в публикации |

## /api/v1/messages

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/messages` | История сообщений |
| GET | `/api/v1/messages/{message_id}` | Сообщение |
| GET | `/api/v1/messages/{message_id}/raw` | Оригинал записи |

## /api/v1/models

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/models` | Список конфигов (без ключей) |
| POST | `/api/v1/models` | Добавить провайдера/модель (OWNER) |
| GET | `/api/v1/models/calls` | Журнал вызовов моделей (§10) |
| GET | `/api/v1/models/purposes` | Назначения моделей и что реально используется |
| GET | `/api/v1/models/resolve/{purpose}` | Цепочка fallback для назначения |
| GET | `/api/v1/models/usage` | Токены и затраты за период (§10) |
| DELETE | `/api/v1/models/{config_id}` | Удалить конфиг (OWNER) |
| GET | `/api/v1/models/{config_id}` | Конфиг модели |
| PATCH | `/api/v1/models/{config_id}` | Обновить конфиг (OWNER) |
| POST | `/api/v1/models/{config_id}/test` | Проверить соединение с провайдером (OWNER) |

## /api/v1/posts

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/posts` | Список публикаций |
| POST | `/api/v1/posts` | Создать черновик публикации |
| GET | `/api/v1/posts/{post_id}` | Публикация |
| PUT | `/api/v1/posts/{post_id}` | Новая версия публикации |
| POST | `/api/v1/posts/{post_id}/approve` | Одобрить (OWNER) |
| POST | `/api/v1/posts/{post_id}/cancel` | Отменить |
| POST | `/api/v1/posts/{post_id}/mark-scheduled` | APPROVED → SCHEDULED |
| GET | `/api/v1/posts/{post_id}/publish-check` | Проверка перед публикацией |
| POST | `/api/v1/posts/{post_id}/reject` | Отклонить (OWNER) |
| POST | `/api/v1/posts/{post_id}/schedule` | Задать время |
| POST | `/api/v1/posts/{post_id}/submit` | На согласование |
| GET | `/api/v1/posts/{post_id}/versions` | Версии публикации |

## /api/v1/publishing

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/publishing/jobs` | Задачи публикации |
| GET | `/api/v1/publishing/jobs/{job_id}` | Задача публикации |
| POST | `/api/v1/publishing/jobs/{job_id}/resolve` | Ручная сверка результата (OWNER) |
| POST | `/api/v1/publishing/posts/{post_id}` | Опубликовать (OWNER) |
| GET | `/api/v1/publishing/status` | Статус публикации |

## /api/v1/research

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/research/claims` | Список утверждений |
| DELETE | `/api/v1/research/claims/{claim_id}` | Удалить утверждение |
| GET | `/api/v1/research/claims/{claim_id}` | Утверждение |
| PATCH | `/api/v1/research/claims/{claim_id}` | Обновить утверждение |
| POST | `/api/v1/research/claims/{claim_id}/attach` | Прикрепить утверждение к публикации |
| POST | `/api/v1/research/claims/{claim_id}/detach` | Снять привязку к публикации |
| POST | `/api/v1/research/claims/{claim_id}/verify` | Подтвердить утверждение (OWNER) |
| GET | `/api/v1/research/posts/{post_id}` | Исследование, прикреплённое к публикации |
| GET | `/api/v1/research/sources` | Список источников |
| POST | `/api/v1/research/sources` | Добавить источник исследования |
| DELETE | `/api/v1/research/sources/{source_id}` | Удалить источник вместе с утверждениями |
| GET | `/api/v1/research/sources/{source_id}` | Источник |
| PATCH | `/api/v1/research/sources/{source_id}` | Обновить источник |
| POST | `/api/v1/research/sources/{source_id}/claims` | Добавить утверждение из источника |

## /api/v1/settings

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/settings/providers` | Состояние AI-провайдеров (без секретов) |
| PUT | `/api/v1/settings/providers/image-generation` | Сохранить провайдера генерации изображений (OWNER) |
| PUT | `/api/v1/settings/providers/image-search` | Сохранить провайдера поиска изображений (OWNER) |
| POST | `/api/v1/settings/providers/image-search/test` | Проверить ключ поиска изображений живым запросом (OWNER) |
| GET | `/api/v1/settings/public` | Безопасные флаги конфигурации |
| PUT | `/api/v1/settings/publishing` | Сохранить токен и канал публикации (OWNER) |
| POST | `/api/v1/settings/publishing/test` | Проверить токен и доступ к каналу (OWNER) |
| PUT | `/api/v1/settings/telegram` | Сохранить настройки бота согласования (OWNER) |
| POST | `/api/v1/settings/telegram/test` | Проверить токен бота живым запросом getMe (OWNER) |

## /api/v1/telegram

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/telegram/me` | Кто я (проверка токена) |
| POST | `/api/v1/telegram/notify/{post_id}` | Отправить публикацию на согласование в Telegram (OWNER) |
| POST | `/api/v1/telegram/set-webhook` | Установить вебхук (OWNER) |
| GET | `/api/v1/telegram/status` | Статус бота |
| POST | `/api/v1/telegram/webhook` | Вебхук Telegram (секретный заголовок) |

## /api/v1/users

| Метод | Путь | Описание |
| --- | --- | --- |
| GET | `/api/v1/users` | Список пользователей |
| POST | `/api/v1/users` | Создать пользователя |
| GET | `/api/v1/users/{user_id}` | Пользователь |
