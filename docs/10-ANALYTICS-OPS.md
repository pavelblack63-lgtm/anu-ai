# Этап 10 — Аналитика и эксплуатация

Этап добавляет внутреннюю аналитику публикаций, расширенный мониторинг,
аудит публикаций и скрипты резервного копирования/восстановления.
Внешние охваты Telegram недоступны — это явно зафиксировано в API и UI.

## 1. Что реализовано

| Компонент | Файл | Назначение |
|-----------|------|-----------|
| Аналитика | `app/api/routes/analytics.py` | сводка публикаций/согласований/медиа |
| Расширенный health | `app/api/routes/health.py` | БД, Hermes, бот, публикатор, LLM, диск |
| Аудит | `app/api/routes/{posts,publishing}.py`, `approval_bot.py` | действия OWNER и Telegram |
| Backup/restore | `infra/scripts/backup.sh`, `restore.sh`, `healthcheck.sh` | PostgreSQL + медиа |
| UI | `frontend/src/pages/Analytics.tsx` | дашборд метрик и мониторинга |

## 2. Аналитика

### Основной канал

Dashboard, «Аналитика», «Анализ канала» и «Розыгрыши» используют `TELEGRAM_CHANNEL_ID`.
Для `@manustylist` это `1224099327` в архиве Telegram Desktop или `-1001224099327`
в Bot API. При совпадении обеих форм приоритет у точного значения из конфигурации.
Порядок добавления и название каналов роли не играют.

`GET /api/v1/channels/primary` возвращает запись основного канала либо `null`.
Если записи нет, показатели канала равны нулю, панель предлагает проверить ID и импорт.
История и полный список каналов остаются доступными. Для смены основного канала
нужно согласованно обновить конфигурацию API, фоновых задач и ботов.

`GET /api/v1/dashboard/summary` и `GET /api/v1/analytics/overview` используют
один расчёт сообщений, активных медиа, идей и классификации. Рубрики и сегменты
считаются по уникальным меткам сообщений этого канала. Импорт, одобрения,
публикации и их задачи также отбираются по каналу. Документы базы знаний
и технический мониторинг сервисов и очередей остаются общими.

### Поля сводки

`GET /api/v1/analytics/overview`:

* `posts` — всего и по статусам;
* `publishing` — задачи, статусы, success rate, `needs_review`,
  последняя публикация, среднее время «approval → publish», 7-дневная
  динамика, список задач на сверку;
* `approvals` — active/invalidated;
* `media` — всего, скопировано, по статусам прав;
* `ideas` — всего и по статусам;
* `knowledge` — документы, чанки, рубрики, сегменты, наличие Brand Voice;
* `channel` — сообщения, с текстом, классифицировано;
* `limitations` — честные ограничения.

**Ограничение:** просмотры/реакции канала недоступны: их нет в экспорте,
а Bot API не отдаёт статистику канала. `success_rate` считается по
внутренним задачам (`published / (published + failed)`), а не по охватам.

## 3. Мониторинг

`GET /api/v1/health/detailed` (авторизованные; при `AUTH_REQUIRED=true`):

* `database` — статус и latency;
* `hermes` — `configured` без опроса; `probe_hermes=true` — реальная
  проверка с таймаутом 3 с;
* `telegram_bot`, `publisher`, `llm` — настроен/нет (без секретов);
* `media` — путь, свободно/всего ГБ;
* `jobs` — `needs_review`, `sending`;
* `attention` — true, если есть задачи, требующие внимания.

Endpoint не создаёт каталоги и не раскрывает токены.

## 4. Аудит

Новые события:

| action | Когда |
|--------|-------|
| `post_approved` / `post_rejected` | согласование в Dashboard |
| `telegram_approve` / `telegram_reject` / `telegram_revise` | callback бота |
| `publish_published` / `publish_failed` / `publish_needs_review` | публикация |
| `publish_resolved_published` / `publish_resolved_failed` | ручная сверка |

Журнал: `GET /api/v1/audit` (OWNER). Пароли/токены не пишутся.

## 5. Backup и restore

Скрипты рассчитаны на окружение с `pg_dump`/`pg_restore`.

```bash
# Переменные (пример)
export BACKUP_DIR=/app/data/backups
export MEDIA_ROOT=/app/data/media
export PGDATABASE=manu
export PGHOST=postgres PGPORT=5432 PGUSER=manu
export PGPASSWORD=...           # не печатается
export BACKUP_RETENTION_DAYS=30

# Создать backup
infra/scripts/backup.sh
# → $BACKUP_DIR/<UTC-время>/{db.dump,media.tar.gz,SHA256SUMS}
```

Восстановление требует явного подтверждения:

```bash
CONFIRM_RESTORE=yes infra/scripts/restore.sh /app/data/backups/20261124T030000Z
```

Скрипт проверяет `SHA256SUMS`, делает `pg_restore --clean --if-exists`
и распаковывает медиа в `MEDIA_ROOT`. Архив медиа хранится относительно
корня, поэтому восстановление не зависит от исходного имени каталога.
**Проверяйте восстановление на отдельной БД/каталоге.**

`BACKUP_DIR` должен быть отдельным каталогом (не `/`, `/app`, `/app/data`).
Ротация удаляет только каталоги с именем UTC-штампа (`YYYYMMDDTHHMMSSZ`),
созданные этим скриптом, и не затрагивает посторонние файлы.

Cron (пример на сервере):

```cron
0 3 * * * cd /app && /app/infra/scripts/backup.sh >> /var/log/manu-backup.log 2>&1
```

## 6. Healthcheck

```bash
MANU_BASE_URL=http://127.0.0.1:8000 infra/scripts/healthcheck.sh
# с проверкой компонентов (нужен токен):
MANU_BASE_URL=... MANU_API_TOKEN=... infra/scripts/healthcheck.sh
```

## 7. Обновление приложения

1. `git pull` (ветка с проверенными изменениями).
2. `cd backend && alembic upgrade head`.
3. Пересобрать/перезапустить backend и frontend (Docker Compose на VPS).
4. Проверить `/api/v1/health/ready` и `/api/v1/health/detailed`.
5. Проверить статусы `needs_review` в аналитике.
6. При откате — вернуть предыдущий образ и, при необходимости,
   восстановить БД из backup (с подтверждением).

Миграции обратимы только там, где есть `downgrade`; для production
предпочтителен backup перед обновлением.

## 8. Тестирование

* `tests/test_analytics.py` — пустая и заполненная сводка (success rate,
  7-дневная динамика, approval latency, лимиты), расширенный health.
* `tests/test_publishing_service.py` — аудит `publish_published` и
  `publish_failed` (с сохранением failed-задачи).
* `tests/test_approval_bot.py` — аудит `telegram_approve`.
* `tests/test_publisher_adapter.py` — неполный успешный ответ Telegram и
  пустой альбом → `AdapterUncertain` (ручная сверка).
* `tests/test_posts.py` — порча полей версии в обход API блокирует
  публикацию (пересчёт `content_hash`).
* `tests/test_create_owner_script.py` — CLI привязывает
  `OWNER_TELEGRAM_ID` к существующему OWNER и создаёт нового с ID.
* Скрипты: `bash -n` для backup/restore/healthcheck; guard `BACKUP_DIR`.
* Реальный цикл backup → проверка sums → restore в другую БД и другой
  `MEDIA_ROOT` выполнен на встроенном PostgreSQL 18.6; ротация не удаляет
  посторонние каталоги.

Итог: **194 passed** (185 этапов 2–9 + 9 ревизии/этапа 10), ruff/format —
чисто, `alembic check` — чисто. Frontend: `npm run build` успешно.

## 9. Ограничения

* Нет метрик охватов/реакций Telegram (объективно недоступны).
* Backup/restore проверены на встроенном PostgreSQL 18.6 (pg_dump/pg_restore
  из `embedded-postgres`): дамп, `SHA256SUMS`, восстановление в другую БД и
  другой `MEDIA_ROOT`, ротация. На VPS/Docker (B1/B2) ещё не выполнялись.
* Планировщик публикаций (Celery/beat) не подключён — Redis/Docker (B2).
* Мониторинг не отправляет алерты; интеграция с внешним мониторингом —
  при появлении инфраструктуры.
