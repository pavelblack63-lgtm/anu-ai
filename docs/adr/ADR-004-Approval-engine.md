# ADR-004: Approval Engine

**Статус:** принято
**Дата:** 2026-11-24
**Основание:** MASTER PROMPT §6.10, §6.11, §6.12, §17

---

## Контекст

**Главное требование проекта:** «Никакой публикации без ручного одобрения» (§23).

Это не бизнес-правило «по умолчанию», а **инвариант**, который должен быть невозможен для обхода — ни AI-агентом, ни Hermes, ни cron, ни worker'ом, ни API endpoint'ом (§6.10).

Сопутствующие требования:
- согласование только от OWNER;
- сохранение ID, даты, хэша одобренного контента, канала, времени;
- изменение чего-либо → аннулирование согласования;
- нельзя публиковать изменённую после согласования версию.

---

## Решение

### 1. Версии неизменяемы

```
posts 1──* post_versions
```

Каждое редактирование создаёт **новую** `post_versions` строку. Старая не меняется. Каждая версия имеет `content_hash` (SHA-256 от нормализованного текста + медиа + форматирования).

### 2. Approval привязан к конкретной версии

```sql
approvals (
  id UUID PK,
  post_id UUID FK,
  post_version_id UUID FK,      -- конкретная версия
  content_hash TEXT NOT NULL,   -- = post_versions.content_hash
  status TEXT NOT NULL,         -- APPROVED | REJECTED | NEEDS_REVISION
  approved_by UUID NOT NULL,    -- OWNER
  approved_channel_id UUID,
  scheduled_at TIMESTAMPTZ,
  created_at TIMESTAMPTZ NOT NULL,
  ...
)
```

### 3. Единственная точка публикации

```python
class PublishingService:
    async def publish(self, job_id, *, idempotency_key) -> PublishResult:
        job = await self._load_job_for_update(job_id)   # SELECT ... FOR UPDATE
        self._assert_publishable(job)                   # статус в {APPROVED, SCHEDULED}
        self._assert_not_cancelled(job)
        self._assert_approved(job)                      # approval существует, APPROVED
        self._assert_hash_matches(job)                  # H(current_version) == approval.content_hash
        self._assert_channel(job)
        self._assert_time(job)
        await self._reserve_idempotency(idempotency_key) # UNIQUE constraint
        ...
```

**Инвариант:** не существует второго кодового пути, отправляющего сообщение в канал. Тест §17 это проверяет.

### 4. Инвалидация при изменении

Любое изменение → пересчёт `content_hash` текущей версии → не совпадает с `approvals.content_hash` → публикация блокируется.

Автоматический `UPDATE approvals SET status='CANCELLED'` при изменении — **дополнительная** защита (denormalized), но **источник истины — сравнение хэшей**. Даже если триггер не сработает, публикация не пройдёт.

Изменения, вызывающие инвалидацию (§6.10):
- текст
- медиа
- форматирование
- дата публикации
- канал

### 5. Проверка роли OWNER

```python
def _assert_owner(self, user) -> None:
    if user.id != channel.owner_user_id or "OWNER" not in user.roles:
        raise PermissionError("Only OWNER may approve")   # fail-closed
```

Для Telegram Bot дополнительно сверяется **Telegram user ID** с `users.telegram_user_id` (§6.11). Наличие бота **не** является подтверждением личности без проверки ID и разрешений.

### 6. Неопределённый результат Telegram

При неопределённом ответе API → `MANUAL_RECONCILIATION`, **без** слепого повтора (§6.12).

---

## Гарантии (требования §17 — обязательны)

| Проверка | Как обеспечено |
| --- | --- |
| `DRAFT` нельзя опубликовать | `_assert_publishable` |
| `REJECTED` нельзя опубликовать | `_assert_publishable` |
| `CANCELLED` нельзя опубликовать | `_assert_not_cancelled` |
| `APPROVED` с другим hash нельзя | `_assert_hash_matches` |
| Изменение текста сбрасывает approval | пересчёт hash + триггер |
| Изменение медиа сбрасывает approval | hash включает media |
| Изменение даты сбрасывает approval | `scheduled_at` в approval + сверка |
| Не-OWNER не может одобрить | `_assert_owner` (fail-closed) |
| Повторная задача не создаёт второй пост | `UNIQUE(idempotency_key)` |
| Hermes не может вызвать публикацию напрямую | ADR-001: нет токена, нет сети, нет эндпоинта |
| Ошибка неопределённого результата не даёт повтора | `MANUAL_RECONCILIATION` |

---

## Альтернативы (отклонены)

| Альтернатива | Почему отклонена |
| --- | --- |
| **Флаг `is_approved` в `posts`** | одна строка перезаписывается — невозможно доказать, что согласована именно эта версия; нарушает требование неизменяемых версий (§12) |
| **Хэш в `posts`, без версий** | то же: изменение затирает след |
| **Approval в памяти/кэше** | потеря при рестарте → публикация без согласования |
| **Проверка approval только в UI** | worker публикует без UI → обход |
| **Проверка approval в cron/Hermes** | Hermes/cron не должны управлять публикацией (§3.3) |
| **Подпись владельца (cryptographic)** | избыточно при RBAC + неизменяемых версиях; усложнение без выигрыша |

---

## Последствия

**Положительные:**
- Обход публикации невозможен архитектурно, а не по договорённости.
- Аудит: видно, кто, когда и какую именно версию одобрил.
- Отказ при любом расхождении (fail-closed).

**Отрицательные:**
- Каждое правка = новая версия → рост таблицы (решается архивизацией).
- `SELECT ... FOR UPDATE` может сериализовать конкурентные публикации (приемлемо для одного канала).

**Риски:**
- Триггер инвалидации не сработает → **митигация:** сравнение хэшей в `publish()` — основная защита, триггер вторичен.
- Нет OWNER в БД → **митигация:** система отказывается публиковать, пока OWNER не настроен.

---

## Связанные решения

- ADR-001 — почему Hermes не может обойти approval
- ADR-003 — как ставится задача публикации
