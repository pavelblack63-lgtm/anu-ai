# Этап 5 — AI и генерация

Документ описывает реализованный AI-слой MANU AI: адаптеры, оркестратор,
роли, LLM-классификацию, генератор идей и базу знаний с эмбеддингами.
Этап завершён в части **кода и тестов**; живые вызовы Hermes/LLM не проверены,
потому что нет ни VPS с Hermes (B1/B2), ни API-ключей (B5). Это ограничение
зафиксировано ниже и не маскируется заглушками.

## 1. Что реализовано

| Компонент | Файл | Назначение |
|-----------|------|-----------|
| `HermesAdapter` (Protocol) | `app/adapters/hermes/base.py` | контракт интеграции (ADR-002) |
| `HttpHermesAdapter` | `app/adapters/hermes/http_adapter.py` | HTTP API server, `Idempotency-Key` |
| `LLMAdapter` (Protocol) | `app/adapters/llm/base.py` | провайдер-агностичный контракт |
| `OpenAICompatibleAdapter` | `app/adapters/llm/openai_compatible.py` | OpenAI/OpenRouter/свой endpoint |
| Ошибки адаптеров | `app/adapters/errors.py` | единая иерархия |
| Роли и маршрутизация | `app/agents/roles.py` | 11 ролей, `TASK_ROLE`, ADR-006 |
| `Orchestrator` | `app/agents/orchestrator.py` | Hermes → fallback LLM, JSON-разбор |
| Промпты ролей | `prompts/<role>/system.md` | канонический и единственный источник инструкций роли (плоские копии `prompts/*.md` удалены на этапе 8 аудита) |
| LLM-классификация | `app/services/channel_analysis.py` | `classify_messages_llm` |
| Генератор идей | `app/services/idea_generator.py` | идеи на истории канала |
| База знаний | `app/services/knowledge.py` | чанки, эмбеддинги, cosine-поиск |
| REST API | `app/api/routes/{hermes,agents,knowledge}.py` + `/analysis/*` | эндпоинты |
| Схемы | `app/schemas/ai.py` | контракты ответов |

## 2. Контракты

### Hermes (по документации, docs/00-AUDIT.md §5)

| Метод адаптера | HTTP |
|----------------|------|
| `health_check()` | `GET /health` |
| `get_capabilities()` | `GET /v1/capabilities` |
| `run_task(...)` | `POST /v1/runs` + `Idempotency-Key` |
| `get_run(id)` | `GET /v1/runs/{id}` |
| `cancel_task(id)` | `POST /v1/runs/{id}/stop` |

Адаптер не выдумывает эндпоинты: используется только то, что зафиксировано
в аудите. `Idempotency-Key` передаётся всегда (свой или сгенерированный),
защищая от дублей задач (§6.12, §17).

### LLM (OpenAI-compatible)

| Метод адаптера | HTTP |
|----------------|------|
| `chat(...)` | `POST /chat/completions` |
| `embed(...)` | `POST /embeddings` |
| `health_check()` | `GET /models` |

Работает с OpenAI, OpenRouter и любым совместимым endpoint'ом. Приложение
не привязано к одному поставщику: активный провайдер задаётся через
`LLM_BASE_URL` / `LLM_API_KEY`.

## 3. Политика fallback (ADR-006)

`Orchestrator.run(task_type, ...)`:

1. Hermes включён и доступен → задача уходит в Hermes.
2. Hermes недоступен/ошибся, а `task_type` входит в
   `ALLOWED_WITHOUT_HERMES` (`text_generation`, `classification`,
   `embedding`, `summarize`) → прямой LLM.
3. Иначе → `AIUnavailable` (HTTP 503).

`research`, `fact_check`, `idea_generation`, `b2b_analysis`, `visual_concept`
и др. **требуют Hermes** — без него возвращается 503, а не выдуманный ответ.

## 4. Роли и промпты

11 ролей из §7: `orchestrator`, `channel_analyst`, `brand_voice_analyst`,
`content_strategist`, `fashion_research_analyst`, `b2b_fashion_analyst`,
`b2c_style_assistant`, `post_writer`, `fact_checker`, `visual_director`,
`quality_editor`. У каждой — `prompts/<role>/system.md` с общими запретами:
русский язык, никаких выдуманных фактов/статистики/ссылок, никакой
публикации без владельца, никаких секретов.

## 5. LLM-классификация

`POST /api/v1/analysis/classify-llm?channel_id=...` — заменяет эвристику
Этапа 4:

* сообщения отправляются пакетами (`batch_size`, по умолчанию 20);
* модель возвращает строго `{"items": [{"id", "rubric", "segment",
  "confidence"}]}`;
* значения валидируются по существующим рубрикам/сегментам, неизвестные
  отбрасываются;
* каждая метка сохраняет `classification_method="llm"`, `confidence` и
  `source_ref = telegram_message_id`;
* если ни одной метки не создано — 503 (честный отказ), а не «200 с нулями»;
* ошибки отдельных пакетов попадают в `errors`, остальные обрабатываются.

Эвристика Этапа 4 остаётся доступной (`POST /analysis/classify`) как
дешёвый baseline и fallback.

## 6. Генерация идей

`POST /api/v1/analysis/ideas/generate` — идеи на истории канала, рубрикаторе,
сегментах и Brand Voice.

Защита от выдумок:
* промпт запрещает новости/проценты/исследования без источника;
* идеи с URL отбрасываются (источников ещё нет до research);
* при нехватке факта ставится `needs_research=true`;
* неизвестные рубрика/сегмент → `NULL` (идея сохраняется, но без привязки).

Идеи сохраняются со статусом `proposed` и доступны в CRUD `/analysis/ideas`.

## 7. База знаний и RAG

* `KnowledgeService.add_document` режет текст на перекрывающиеся чанки
  (`size=800`, `overlap=100`), сохраняет документ и чанки.
* При настроенном LLM вычисляются эмбеддинги (`VECTOR(1536)`, батчи по 32).
  Размерность проверяется: неверная → 502, а не тихая порча индекса.
* Без LLM документ сохраняется (`embedded=false`) и доступен для чтения,
  но не для поиска: `POST /knowledge/search` вернёт 503.
* `POST /knowledge/search` — косинусное расстояние pgvector, топ-N чанков
  с названием документа и расстоянием.

Ограничение: схема закрепляет размерность 1536 (например,
`text-embedding-3-small`). Для моделей другой размерности потребуется
миграция столбца — это осознанное решение, зафиксированное здесь.

## 8. API

| Метод | Путь | Назначение |
|-------|------|-----------|
| GET | `/api/v1/hermes/health` | состояние Hermes (200 даже при недоступности, `ok=false`) |
| GET | `/api/v1/hermes/capabilities` | возможности Hermes (503, если недоступен) |
| GET | `/api/v1/agents/roles` | роли и право работы без Hermes |
| POST | `/api/v1/agents/run` | выполнить AI-задачу |
| POST | `/api/v1/analysis/classify-llm` | LLM-классификация |
| POST | `/api/v1/analysis/ideas/generate` | генерация идей |
| POST | `/api/v1/knowledge/documents` | добавить документ |
| GET | `/api/v1/knowledge/documents` | список документов |
| POST | `/api/v1/knowledge/search` | семантический поиск |

Коды ошибок: 503 — нет исполнителя/провайдера; 502 — некорректный ответ
провайдера; 504 — таймаут; 422 — неверный запрос. Секреты в ответы и логи
не попадают.

## 9. Настройка

```dotenv
# Прямой LLM (fallback и эмбеддинги)
LLM_BASE_URL=https://api.openai.com/v1
LLM_API_KEY=...
LLM_MODEL_TEXT=gpt-4o-mini
LLM_MODEL_EMBEDDING=text-embedding-3-small

# Hermes API server на хосте: host.docker.internal -> 172.17.0.1 (docker0),
# маршрут профиля manu в multiplex-слушателе Hermes
HERMES_BASE_URL=http://host.docker.internal:8642/p/manu
HERMES_API_KEY=...
HERMES_ENABLED=true
```

## 10. Тестирование

Новые тесты (35):

* `tests/test_adapters.py` — Hermes и LLM на `httpx.MockTransport`:
  health/capabilities/run/get/cancel, `Idempotency-Key`, `Authorization`,
  таймауты, не-JSON, ошибки без утечки ключа, `response_format=json`,
  эмбеддинги и несовпадение размеров; Orchestrator: приоритет Hermes,
  fallback, запрет research без Hermes, повтор JSON, парсер;
* `tests/test_services_ai.py` — генератор идей (фильтрация URL/невалидных,
  привязка к рубрике/сегменту), чанкинг, ингест с/без LLM, размерность,
  порядок cosine-поиска;
* `tests/test_ai_api.py` — роли, `/agents/run`, Hermes health/capabilities,
  `classify-llm` (успех, 503 без AI, 404), `ideas/generate`, knowledge
  ingest/search, 503 без LLM.

Итог: **89 passed** (54 Этапа 3–4 + 35 Этапа 5), `ruff check` и
`ruff format --check` — чисто.

## 11. Ограничения и следующий шаг

* Живые Hermes/LLM не вызывались: нет VPS (B1/B2) и ключей (B5).
  Адаптеры проверены на mock-транспорте; реальные вызовы будут проверены
  при развёртывании/получении ключей.
* Hermes-задачи с `unattended_mode: deny` потребуют `POST /v1/runs/{id}/approval`
  — это Этап 8/9, эндпоинт MANU пока не реализует approval-поток Hermes.
* Стриминг SSE (`/v1/runs/{id}/events`) не используется: реализован polling
  `GET /v1/runs/{id}` с таймаутом. Стриминг — оптимизация следующего шага.
* RAG-поиск есть, но массовая индексация архива и генерация постов с
  цитированием источников — Этап 5.5/6.
