# Доработка публикаций (revision workflow)

Полный цикл «На доработку»: ревьюер возвращает публикацию с замечанием,
редактор (или AI) готовит новую версию, публикация снова уходит на
согласование. Правило 1 не меняется: одобряет только OWNER, публикует
только `PublishingService.publish()`.

## 1. Статусы

```
DRAFT / REJECTED / IDEA ──submit──► IN_REVIEW
IN_REVIEW ──approve (OWNER)──► APPROVED
IN_REVIEW ──reject (OWNER)──► REJECTED
IN_REVIEW ──«На доработку» (OWNER/EDITOR)──► REVISION
REVISION ──правка (PUT) / AI rework──► новая версия vN+1
REVISION ──submit──► IN_REVIEW   (открытый запрос закрывается как addressed)
```

* `REVISION` — публикация «на доработке»: согласование аннулировано,
  есть открытый запрос с комментарием. В этом статусе публиковать нельзя
  (`assert_publishable` разрешает только APPROVED/SCHEDULED).
* Правка в `REVISION` создаёт новую версию, но **не** сбрасывает статус в
  DRAFT: публикация остаётся на доработке, пока редактор не отправит её
  заново. Правка из любого другого статуса по-прежнему возвращает DRAFT.
* `submit` принимает DRAFT, REJECTED, IDEA и REVISION.

## 2. Данные

* `posts.revision_comment` — комментарий последнего запроса (что исправить);
* `posts.revision_requested_at`, `posts.revision_requested_by_id` — кто и когда;
* `posts.revision_round` — номер раунда доработки (0 — не было);
* `post_revisions` — история запросов: `post_id`, `post_version_id` (какая
  версия возвращена), `requested_by_id`, `comment`, `status`
  (`open | addressed | cancelled`), `created_at`, `addressed_at`,
  `addressed_version_id` (версия, закрывшая запрос).

Миграция: `alembic/versions/a7c4e2d91f30_revision_workflow.py`
(`down_revision = f2a1c9d7b3e4`).

## 3. API

| Метод | Путь | Роль | Назначение |
|-------|------|------|-----------|
| POST | `/api/v1/posts/{id}/revision` | OWNER/EDITOR | IN_REVIEW → REVISION; тело `{"comment": "..."}` |
| POST | `/api/v1/posts/{id}/rework` | OWNER/EDITOR | AI переписывает версию по комментарию → vN+1 → IN_REVIEW |
| GET | `/api/v1/posts/{id}/revisions` | — | история запросов доработки |

`PostOut` дополнительно отдаёт `revision_comment`, `revision_requested_at`,
`revision_requested_by_id`, `revision_round`.

Коды: 403 — не OWNER/EDITOR; 409 — недопустимый статус; 503 — AI-провайдер
не настроен (честный отказ, публикация не меняется).

## 4. Telegram-бот

1. Кнопка «↩️ На доработку» → `PostService.request_revision` (статус REVISION,
   открытый `PostRevision`, аудит `telegram_revise`), сообщение помечается
   «↩️ Возвращено на доработку».
2. Бот присылает отдельное сообщение «✏️ Что исправить?» и ждёт ответ.
3. Следующее **текстовое** сообщение этого же пользователя (в пределах
   открытого запроса) прикрепляется к запросу как `comment`; повторные
   сообщения комментарий не перезаписывают. Аудит: `revision_comment`.
   Тексты без открытого запроса бот не перехватывает.
4. После правки/`submit` карточка согласования уходит всем OWNER/EDITOR
   (как и раньше — через `notify_review`), в тексте карточки видно
   «↩️ Доработка, раунд N: комментарий».

## 5. AI-доработка

**Автозапуск:** любой запрос на доработку запускает AI сразу — без кнопки
«Доработать». В Telegram: «На доработку» → комментарий одним сообщением (или «—»
без замечаний) → бот сам вызывает `RevisionReworkService.rework`, пост возвращается
в IN_REVIEW новой версией и ревьюеры получают новую карточку. В Dashboard/API:
`POST /posts/{id}/revision` с комментарием возвращает уже переписанную версию.
Флаг: `AUTO_REWORK_ENABLED` (по умолчанию true); при недоступном AI пост остаётся
в REVISION, ошибка показывается человеку (fail-explicit).

`RevisionReworkService` (`app/services/revisions.py`) вызывает `Orchestrator`
с типом задачи `text_generation` (роль `post_writer`, разрешена без Hermes
по ADR-006), `json_output=True`. В payload: комментарий ревьюера, текущие
заголовок и текст (без подписи канала), номер раунда; ожидаемый ответ —
`{"title": "...", "content": "..."}`.

Правило доработки: помимо замечания ревьюера модель обязана **переформатировать текст
в более читабельный вид** — короткие абзацы (1–3 строки), пустая строка между блоками,
один абзац = одна мысль, списки для перечислений из 3+ пунктов. Правило
обязательно для AI-доработки (промпт LLM) и продублировано в подсказке бота; ручная
правка в Dashboard и API-правки его не валидируют.

Результат: новая версия (vN+1) через `update_content` (`telegram_entities=[]`,
простой `editor_doc`), затем `submit` — запрос закрывается как `addressed`,
публикация возвращается в IN_REVIEW, ревьюеры получают карточку. Аудит:
`post_reworked_ai`.

Если LLM/Hermes не настроены — `AIUnavailable` → HTTP 503, публикация
остаётся в REVISION; никаких подмен и фейковых правок.

## 6. UI («Публикации»)

* статус REVISION в фильтре и бейдже, в строке — комментарий ревьюера;
* кнопка «На доработку» (OWNER/EDITOR) у IN_REVIEW, «Доработать с AI» у REVISION;
* кнопка «Редактировать» у любого редактируемого статуса: карточка с
  заголовком и текстом, сохранение создаёт новую версию (PUT /posts/{id});
* «На согласование» доступна для DRAFT / REJECTED / REVISION.

## 7. Тесты

`backend/tests/test_revision_flow.py` (17 тестов): статус и открытый запрос,
права VIEWER/EDITOR, submit из REVISION и закрытие запроса, сохранение
REVISION при правке, отмена закрывает запрос, раунды, AI rework (успех,
ошибка контента, отсутствие AI, неверный статус), бот (запрос комментария,
прикрепление текста, чужой пользователь, повторное сообщение), API-сценарий
целиком. Обновлён `tests/test_approval_bot.py::test_callback_revise`.

## 8. Развёртывание

После изменений пересобрать образы `backend`, `worker`, `beat`, `frontend`,
`telegram_bot`, применить `alembic upgrade head` (миграция `a7c4e2d91f30`)
и пересоздать контейнеры.
