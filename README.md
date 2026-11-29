# MANU AI

Интеллектуальная платформа управления Telegram-каналом **`@manustylist`** — цифровой редактор fashion-бренда.

> Не «ещё один Telegram AI-бот». Платформа знает историю бренда, понимает аудиторию,
> умеет исследовать fashion-индустрию, создавать профессиональный контент, работать с визуалом,
> планировать публикации и управлять редакционным процессом.
>
> **Никакой публикации без ручного одобрения. Никаких выдуманных фактов. Никакой потери контроля над данными.**

---

## Архитектура

```
Hermes Agent  — интеллектуальное ядро, исполнитель AI-задач (отдельная система, строго изолирована)
MANU AI       — знания бренда, бизнес-логика, UX, редакционный процесс, публикации
```

MANU взаимодействует с Hermes **только** через `HermesAdapter` (HTTP API server).
Hermes **не имеет доступа** к токену публикации, БД MANU и `.env` MANU — гарантировано архитектурно.

Подробнее: [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)

---

## Документация

| Документ | Содержание |
| --- | --- |
| [`docs/00-AUDIT.md`](docs/00-AUDIT.md) | Аудит окружения, VPS, Telegram-архива, документации Hermes |
| [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) | Схемы сервисов и интеграции, структура, модель данных, изоляция, approval |
| [`docs/HERMES_INTEGRATION.md`](docs/HERMES_INTEGRATION.md) | Установка Hermes, конфигурация профиля, HermesAdapter |
| [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) | Аудит VPS, последовательность развёртывания, backup, чек-листы |
| [`docs/SECURITY.md`](docs/SECURITY.md) | Модель безопасности |
| [`docs/DATABASE.md`](docs/DATABASE.md) | Структура PostgreSQL |
| [`docs/API.md`](docs/API.md) | REST API |
| [`docs/adr/`](docs/adr/) | ADR-001…006 — принятые архитектурные решения |
| [`AGENTS.md`](AGENTS.md) | Контекст проекта для AI-ассистентов |

---

## Функциональность

- 📊 **Dashboard** — публикации, согласования, задачи AI, статусы сервисов, аналитика
- 🎯 **Контент-стратегия** — рубрики, аудитории, пропорции, сезонные планы (настраиваются в UI)
- 💡 **Генератор идей** — на основе истории канала, стратегии, сезона, трендов
- 🔍 **Research Engine** — источники с FACT / INTERPRETATION / FORECAST / OPINION
- ✍️ **Генератор публикаций** — 11 режимов, несколько вариантов, авторский стиль
- ✅ **Fact Checking** — критические ошибки блокируют согласование
- 🖼️ **Image Engine** — поиск, генерация, медиатека, проверка лицензий
- 📝 **Редактор** — предпросмотр Telegram, версии, сравнение
- 📅 **Контент-календарь** — день/неделя/месяц, фильтры, перенос
- 🔐 **Approval Engine** — согласование только OWNER, hash-верификация
- 🤖 **Telegram Approval Bot** — уведомления и согласование
- 🚀 **Publishing Engine** — идемпотентность, ручная сверка при неопределённом ответе
- 📈 **Аналитика** — метрики публикаций, отчёты

---

## Стек

**Backend:** Python 3.12+, FastAPI, Pydantic, SQLAlchemy 2, Alembic
**БД:** PostgreSQL 16 + pgvector, Redis 7
**Задачи:** Celery + beat
**Frontend:** React, TypeScript, Vite, Tailwind, shadcn/ui, TanStack Query, Zustand, TipTap
**Инфра:** Ubuntu 24.04, Docker, Docker Compose, Caddy
**AI:** Hermes Agent + адаптеры LLM (OpenAI, Anthropic, Gemini, OpenRouter, custom)

---

## Начало работы

> ⚠️ **Развёртывание требует VPS Ubuntu 24.04.** Текущее окружение — контейнер без Docker-демона.
> См. [`docs/00-AUDIT.md`](docs/00-AUDIT.md) §3 (блокер B1) и [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md).

### 1. Локальная разработка (без VPS)

```bash
# Backend
cd backend
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload

# Тесты
pytest

# Frontend
cd frontend
npm install
npm run dev
```

### 2. Полное развёртывание (VPS)

См. [`docs/DEPLOYMENT.md`](docs/DEPLOYMENT.md) §4 — поэтапная последовательность.

```bash
cp .env.example .env       # заполнить секреты
docker compose up -d
docker compose exec backend alembic upgrade head
```

### 3. Импорт Telegram-архива

Архив уже положен: `data/import/source/result.json`
(2537 сообщений, 2020-04 → 2026-11, канал ID `1224099327`).

---

## Секреты

Все секреты — **только** в `.env` (в `.gitignore`).

| Секрет | Где хранится |
| --- | --- |
| `DATABASE_URL` | `.env` MANU |
| `TELEGRAM_BOT_TOKEN` (Approval Bot) | `.env` MANU |
| `TELEGRAM_CHANNEL_TOKEN` (публикация) | `.env` MANU — **никогда у Hermes** |
| `API_SERVER_KEY` (Hermes) | `.env` профиля `manu` Hermes |
| `*_API_KEY` (LLM) | `.env` (MANU и/или Hermes) |

**Секретов в Git и в логах быть не должно.**

---

## Тесты

```bash
cd backend && pytest
```

Критические проверки согласования и публикации — см. `AGENTS.md` и MASTER PROMPT §17.
Система **не считается готовой**, пока они не проходят.

---

## Лицензия

MIT (планируется).
