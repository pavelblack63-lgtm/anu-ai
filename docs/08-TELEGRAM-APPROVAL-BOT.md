# Этап 8 — Telegram Approval Bot

Реализован бот согласования **без токена**: адаптер Bot API, безопасная
проверка владельца, одноразовые callback-токены и вебхук. Живая отправка
сообщений не выполнялась — токена нет (B3). Всё проверено на mock-транспорте;
при появлении токена останется только задать переменные окружения.

## 1. Что реализовано

| Компонент | Файл | Назначение |
|-----------|------|-----------|
| `TelegramBot` (Protocol) | `app/adapters/telegram/base.py` | контракт Bot API |
| `HttpTelegramBot` | `app/adapters/telegram/http_bot.py` | getMe, sendMessage, sendPhoto, sendMediaGroup, editMessageText, editMessageCaption, answerCallbackQuery, setWebhook |
| `ApprovalBotService` | `app/services/approval_bot.py` | уведомления, callback, проверка OWNER |
| `TelegramApprovalMessage` | `app/domain/models.py` | уведомление + одноразовый токен |
| API | `app/api/routes/telegram_bot.py` | status, me, notify, webhook, set-webhook |
| Миграция | `2578edee5b01_telegram_approval_messages.py` | таблица уведомлений |
| UI | `frontend/src/pages/Posts.tsx`, `Settings.tsx` | кнопка «В Telegram», статус бота |

## 2. Поток согласования

1. Публикация переводится в `IN_REVIEW` (`POST /posts/{id}/submit`).
2. OWNER нажимает «В Telegram» в Dashboard →
   `POST /api/v1/telegram/notify/{post_id}`.
3. Бот отправляет карточку с версией, временем, текстом и кнопками
   «Одобрить», «Отклонить», «На доработку», «Открыть Dashboard»:
   * одно фото — одно сообщение: `sendPhoto`, caption = текст карточки,
     кнопки inline под фото (caption режется до 1024; для длинного текста
     HTML снимается до простого текста и добавляется пометка об обрезке);
   * 2–10 фото — `sendMediaGroup` с подписью, кнопки отдельным сообщением «👇»;
   * фото нет, права не `owned/clear` или сбой адаптера — текстовая карточка.
4. Нажатие приходит вебхуком `POST /api/v1/telegram/webhook`
   (заголовок `X-Telegram-Bot-Api-Secret-Token`).
5. Бот проверяет владельца и роль OWNER, версию публикации и одноразовый
   токен, затем вызывает тот же `PostService.approve/reject`.
6. Сообщение редактируется: для текстовой карточки `editMessageText`, для фото-карточки — `editMessageCaption`; кнопки убираются, показывается результат.

Бот **не публикует**: он только меняет статус согласования. Публикация —
Этап 9, отдельный Publishing Service с отдельным токеном.

## 3. Безопасность (fail-closed)

| Проверка | Поведение |
|----------|-----------|
| Нет `TELEGRAM_BOT_TOKEN` | 503, уведомление не отправляется |
| Нет `TELEGRAM_OWNER_USER_ID` | 503, callback не обрабатывается |
| Нет `TELEGRAM_WEBHOOK_SECRET` | 503 на вебхук |
| Неверный секрет вебхука | 403 |
| Callback не от владельца | `handled=false`, «Нет доступа» |
| Пользователь без роли OWNER | `handled=false`, согласование не применяется |
| Устаревшая версия публикации | `expired`, approval не создаётся |
| Повторное нажатие | «Уже обработано», повторного approval нет |
| Подмена callback_data | бессмысленна: данные берутся из БД по токену |

Токен бота не попадает в сообщения об ошибках и логи; в API не возвращается
`callback_token`.

## 4. API

| Метод | Путь | Доступ |
|-------|------|--------|
| GET | `/api/v1/telegram/status` | публично (только флаги, без секретов) |
| GET | `/api/v1/telegram/me` | OWNER |
| POST | `/api/v1/telegram/notify/{post_id}` | OWNER |
| POST | `/api/v1/telegram/webhook` | секрет вебхука |
| POST | `/api/v1/telegram/set-webhook` | OWNER |

## 5. Настройка при появлении токена

```dotenv
TELEGRAM_BOT_TOKEN=...
TELEGRAM_BOT_USERNAME=manu_approval_bot
TELEGRAM_OWNER_USER_ID=123456789
TELEGRAM_WEBHOOK_SECRET=<случайная строка>
TELEGRAM_WEBHOOK_URL=https://<домен>/api/v1/telegram/webhook
TELEGRAM_DASHBOARD_URL=https://<домен>
```

Локальный approval-бот этого проекта — `@manu_stylist_bot`. Токен хранится
только в gitignored-файле `secrets/telegram.env` (chmod 600) и загружается
перед запуском:

```bash
set -a; . secrets/telegram.env; set +a
```

`TELEGRAM_OWNER_USER_ID` привязан к профилю OWNER; живая отправка сообщения
проверена. Публичный `TELEGRAM_WEBHOOK_URL` пока не задан, поэтому
callback-кнопки не работают. Вебхук требует публичный HTTPS; локальный
`127.0.0.1` Telegram не принимает.

OWNER создаётся или обновляется CLI (идемпотентно по email):

```bash
OWNER_EMAIL=owner@example.com OWNER_PASSWORD='...' \
OWNER_TELEGRAM_ID=123456789 \
../.venv/bin/python -m app.scripts.create_owner
```

Повторный запуск привязывает `OWNER_TELEGRAM_ID` к существующему профилю.
Затем `POST /api/v1/telegram/set-webhook` (OWNER) — регистрирует вебхук.

## 6. Тестирование

* `tests/test_telegram_adapter.py` — MockTransport: getMe, sendMessage,
  editMessageText, answerCallbackQuery, setWebhook, `secret_token`,
  ошибка без утечки токена, отсутствие токена.
* `tests/test_approval_bot.py` — уведомление с клавиатурой и сохранением,
  approve/revise, чужой пользователь, пользователь без OWNER, устаревшая
  версия, повторное нажатие, отсутствие owner id; API: notify, webhook
  (403/200), status/me, 503 без токена и без секрета.

Итог: **164 passed** (147 этапов 2–7 + 17 этапа 8), ruff/format — чисто,
`alembic check` — чисто. Frontend: `npm run build` успешно.

## 7. Ограничения и следующий шаг

* Токен `@manu_stylist_bot` проверен живым `getMe`; owner ID привязан к
  профилю OWNER и проверен живой отправкой сообщения. Публичный
  `TELEGRAM_WEBHOOK_URL` отсутствует, поэтому callback-кнопки ещё не
  проверены (нужен публичный HTTPS).
* В карточке показываются фото версии (до 3, с правами `owned`/`clear`) —
  `sendPhoto` (одно фото) или `sendMediaGroup` (2–3 фото); длинный текст
  карточки в подписи сокращается с пометкой «полный текст в Dashboard».
* Long polling не реализован — только вебхук (рекомендуемый Telegram способ).
* Этап 9 (Publishing Engine) должен использовать `PostService.assert_publishable`
  непосредственно перед отправкой и отдельный токен с правами публикации.
