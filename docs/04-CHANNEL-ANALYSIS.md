# Этап 4 — Анализ канала

Документ описывает реализованный анализ Telegram-канала `@manustylist`
(МАСТЕР-ПРОМПТ §5, §6.2, §8; ADR-005). Этап завершён: рубрикатор, сегменты,
тематическое профилирование и Brand Voice Profile построены на реальном архиве.

## 1. Что реализовано

| Компонент | Где | Назначение |
|-----------|-----|-----------|
| `AudienceSegment` | `app/domain/models.py` | 3 сегмента: `B2C_STYLE`, `B2B_FASHION`, `GENERAL_FASHION` (§5.2) |
| `Rubric` | `app/domain/models.py` | 9 рубрик (§5.3); доли, приоритет и сезонность — настраиваются |
| `MessageTheme` | `app/domain/models.py` | тематическая метка сообщения со ссылкой `source_ref` |
| `BrandVoiceProfile` | `app/domain/models.py` | профиль авторского стиля (§5.4) |
| `BrandVoiceExample` | `app/domain/models.py` | реальные примеры с `telegram_message_id` |
| `KnowledgeDocument` / `KnowledgeChunk` | `app/domain/models.py` | база знаний + pgvector(1536) для будущего RAG (§8) |
| `ContentIdea` | `app/domain/models.py` | идеи контента (§6.3) |
| `ChannelAnalysisService` | `app/services/channel_analysis.py` | классификация, отчёт, Brand Voice |
| REST API `/api/v1/analysis/*` | `app/api/routes/analysis.py` | управление рубриками, сегментами, идеями; анализ |

Миграции: `7e4e3961f0ad` (базовые таблицы Этапа 4), `a25a5feaa2b1`
(`channel_id` у профиля стиля и идей). Начальная схема включает
`CREATE EXTENSION IF NOT EXISTS vector`.

## 2. Метод классификации и его честные границы

Классификация — **прозрачная эвристика по ключевым словам** (основы слов,
регистронезависимо). Это осознанное решение для Этапа 4:

* каждая метка хранит `classification_method = "keyword_heuristic"`,
  `confidence` (0.5 + 0.1·n, максимум 0.9) и `keywords_matched`;
* отчёт содержит предупреждение, что это **не точная статистика**;
* сообщения без совпадений **не получают фиктивную метку** — они попадают
  в `unclassified`, а не в «прочие»;
* все метки ссылаются на исходное сообщение через
  `source_ref = "telegram_message_id=<id>"` (§5.5).

Это соответствует требованию «не выдавай приблизительную классификацию по
ключевым словам за точную статистику». На Этапе 5 эвристику заменит
LLM-классификация (`classification_method = "llm"`), при этом структура
данных и API останутся прежними.

### Результат на реальном архиве (2537 записей)

* сообщений с текстом — **1230**, без текста — **1307** (медиа без подписи + 20 service);
* классифицировано — **957** (77.8% сообщений с текстом);
* не классифицировано — **273** (нет ключевых слов из словарей);
* распределение по рубрикам (сумма ≤ 957, т.к. часть меток имеет только сегмент):
  Гардероб 337, Стиль и личность 325, Модные тенденции 96, Практика стилиста 62,
  Fashion Product 47, Вовлечение аудитории 45, Услуги 25, Аналитика рынка 7,
  Бизнес одежды 7;
* распределение по сегментам: B2C_STYLE 652, B2B_FASHION 99, GENERAL_FASHION 66.

Цифры не выдуманы: они вычисляются из `imported_messages` и
`message_themes`, а тест `test_classify_real_archive` сверяет их с БД.

## 3. Brand Voice Profile

`ChannelAnalysisService.build_brand_voice_profile()` строит профиль по
реальным публикациям:

* общая характеристика голоса и доминирующие темы;
* характеристики B2C / B2B / продающих / экспертных публикаций;
* список нежелательных конструкций;
* рекомендации по длине, структуре, эмодзи и частоте CTA;
* до 3 реальных примеров на рубрику (`BrandVoiceExample.quote`,
  `telegram_message_id`).

Профиль **не копирует целые публикации** и не сводит всё к шаблону: примеры
ограничены 200 символами, а характеристики — обобщения. Перестроение профиля
идемпотентно: прежний профиль канала заменяется новым (тест
`test_brand_voice_rebuild_replaces_previous`).

Изменение профиля на основе правок владельца (МАСТЕР-ПРОМПТ §8.1) —
отдельный экран на Этапе 5; сейчас профиль строится только по архиву.

## 4. API

| Метод | Путь | Назначение |
|-------|------|-----------|
| GET | `/api/v1/analysis/rubrics` | список рубрик |
| POST | `/api/v1/analysis/rubrics` | создать рубрику (409 при дубле slug) |
| GET/PUT/DELETE | `/api/v1/analysis/rubrics/{id}` | чтение/правка/удаление |
| GET | `/api/v1/analysis/segments` | список сегментов |
| POST | `/api/v1/analysis/segments` | создать сегмент (409 при дубле code) |
| GET/PUT/DELETE | `/api/v1/analysis/segments/{id}` | чтение/правка/удаление |
| POST | `/api/v1/analysis/bootstrap` | идемпотентно создать 3 сегмента + 9 рубрик |
| POST | `/api/v1/analysis/classify?channel_id=...` | классифицировать сообщения |
| GET | `/api/v1/analysis/report?channel_id=...` | отчёт без изменения данных |
| GET | `/api/v1/analysis/themes?channel_id=...` | метки с фильтрами rubric/segment |
| POST | `/api/v1/analysis/brand-voice?channel_id=...` | построить профиль стиля |
| GET | `/api/v1/analysis/brand-voice?channel_id=...` | активный профиль |
| POST/GET | `/api/v1/analysis/ideas` | создать / список идей |
| GET/PUT/DELETE | `/api/v1/analysis/ideas/{id}` | чтение/правка/удаление |

`GET /analysis/report` не имеет побочных эффектов: он агрегирует уже
сохранённые метки (в отличие от `classify`, который переклассифицирует).

## 5. Как воспроизвести

```bash
cd backend
../.venv/bin/python -m alembic upgrade head

# сервер
ENVIRONMENT=development ../.venv/bin/python -m uvicorn app.main:app --port 8642

# импорт архива (Этап 3)
curl -X POST "http://127.0.0.1:8642/api/v1/import" \
  --get --data-urlencode \
  "media_root=/path/to/ChatExport_2026-11-23 (1)"

# анализ (Этап 4)
CID=$(curl -s http://127.0.0.1:8642/api/v1/channels | python -c 'import sys,json;print(json.load(sys.stdin)[0]["id"])')
curl -X POST http://127.0.0.1:8642/api/v1/analysis/bootstrap
curl -X POST "http://127.0.0.1:8642/api/v1/analysis/classify?channel_id=$CID"
curl -X POST "http://127.0.0.1:8642/api/v1/analysis/brand-voice?channel_id=$CID"
```

## 6. Тесты

`backend/tests/test_analysis.py` — 15 тестов:

* unit: поиск основ слов, выбор категории, отсутствие совпадений,
  согласованность рубрик и сегментов;
* справочники: создание 3 сегментов и 9 рубрик, идемпотентность;
* сервис: классификация реального архива (сверка с БД), отсутствие дублей
  при повторной классификации, Brand Voice на реальных сообщениях,
  замена прежнего профиля;
* API: полный сценарий (импорт → bootstrap → classify → report → themes →
  brand-voice → CRUD идей), 404 на неизвестный канал, 409 на дубли,
  CRUD рубрик и сегментов.

Итог: **54 passed** (39 Этапа 3 + 15 Этапа 4), `ruff check` и
`ruff format --check` — чисто.

## 7. Ограничения и следующий шаг

* классификация эвристическая — точность ограничена словарями; LLM-классификация
  и ручная корректировка запланированы на Этап 5;
* `KnowledgeChunk.embedding` (pgvector 1536) создан, но эмбеддинги ещё не
  вычисляются — RAG подключается на Этапе 5 вместе с LLM-провайдерами;
* идеи контента создаются вручную через API; генератор идей на основе
  стратегии и сезона — Этап 5.
