# Архитектура проекта

Документ описывает устройство проекта: модули, их ответственность,
взаимодействие и принятые решения.

---

## 1. Принципы

1. **Модульность.** Каждый модуль — отдельный пакет с публичным интерфейсом
   в `__init__.py`. Внутренние детали не протекают наружу.
2. **Одна ответственность.** Модуль работы с БД не знает про MAX, модуль MAX
   не знает про SQL, модуль ассистента не знает про мессенджер.
3. **Общий модуль — единственное место, где модули встречаются.**
   `bot/core/orchestrator.py` вызывает репозитории и провайдера ответов.
4. **Секреты только из `.env`.** Никаких ключей в коде; все настройки читаются
   в `bot/config.py` после `load_env()`.
5. **Отказоустойчивость.** Падение внешнего сервиса не должно ронять бота:
   есть резервный провайдер, повторные попытки и «щадящая» обработка ошибок.

---

## 2. Модули

### 2.1. Модуль интеграции с MAX — `bot/max/`, `bot/web/`

| Файл | Ответственность |
|---|---|
| `models.py` | Разбор `Update` (message_created, bot_started, message_callback, …) в датаклассы `IncomingMessage`, `User`, `Recipient`, `Callback` |
| `client.py` | HTTP-клиент Bot API: `get_me`, `get_updates` (long polling), `send_message`, `send_typing`, `subscribe_webhook`, `answer_callback`; разбиение длинных ответов |
| `polling.py` | Цикл long polling с обработкой сигналов остановки |
| `bot/web/app.py` | FastAPI-сервер: `POST /webhook/max` (проверка секрета, ответ 200 ≤ 30 с, обработка в фоне), `GET /health` |

Особенности, заложенные по документации MAX:

* базовый адрес `https://platform-api2.max.ru` (обязателен с 19.07.2026);
* токен в заголовке `Authorization` **без** префикса `Bearer`;
* лимит 4000 символов на сообщение — длинные ответы режутся по абзацам;
* не более 2 сообщений в секунду в один чат — пауза 0.55 с между частями;
* секрет webhook приходит в заголовке `X-Max-Bot-Api-Secret`;
* поддержка корневого сертификата Минцифры (`MAX_CA_BUNDLE`).

### 2.2. Модуль интеграции с БД — `bot/db/`

| Файл | Ответственность |
|---|---|
| `models.py` | ORM-модели SQLAlchemy 2.x |
| `session.py` | `Database`: движок, пул соединений, `session_scope()`, `healthcheck()`, создание схемы |
| `repository.py` | `UserRepository`, `MessageRepository`, `KbRepository` — весь набор функций доступа к данным |

**Схема данных:**

```
users (id, max_user_id UNIQUE, username, first_name, last_name, locale,
       is_admin, last_seen_at, total_requests, created_at, updated_at)
  │ 1
  │
  │ N
dialogs (id, max_chat_id UNIQUE, chat_type, title, user_id FK, last_activity_at)
  │ 1
  │
  │ N
messages (id, dialog_id FK, user_id FK, role, text, sources JSON,
          provider, latency_ms, prompt_tokens, completion_tokens, error, created_at)

kb_documents (id, path UNIQUE, title, source_url, content_hash,
              size_bytes, yandex_file_id, created_at, updated_at)
  │ 1
  │
  │ N
kb_chunks (id, document_id FK, ordinal, heading, content,
           content_hash, token_estimate)

kb_sync_runs (id, status, started_at, finished_at, documents_total,
              documents_updated, chunks_total, error)
```

* `users` — пользователи MAX;
* `dialogs`, `messages` — история взаимодействий (требование практики);
* `kb_documents`, `kb_chunks` — база знаний и её фрагменты;
* `kb_sync_runs` — журнал синхронизаций (когда, что, сколько, с какой ошибкой).

`MessageRepository.history()` отдаёт последние N реплик — это контекст,
который передаётся в LLM.

### 2.3. Модуль Yandex Assistant — `bot/assistant/`

| Файл | Ответственность |
|---|---|
| `base.py` | Общие типы: `Answer`, `Source`, протокол `AnswerProvider` |
| `yandex.py` | `YandexAssistant`: диалог → запуск → ожидание → ответ; загрузка документов в облако и наполнение поискового индекса |
| `kb.py` | `HhDocsLoader` (скачивание из GitHub), `split_markdown()` (нарезка), `KnowledgeBaseSynchronizer` (БД + облако) |
| `local.py` | `LocalAssistant`: BM25-подобный поиск по фрагментам в БД — резерв и офлайн-режим |
| `prompts.py` | Инструкция ассистента, приветствие, справка и служебные тексты |

**Цикл ответа Yandex Assistant:**

```
POST /assistants/v1/threads                      → threadId
POST /assistants/v1/threads/{id}/messages        → сообщение пользователя
POST /assistants/v1/runs                         → runId
GET  /assistants/v1/runs/{runId}   (polling)     → status = COMPLETED
GET  /assistants/v1/messages?threadId=...        → текст ответа + citations
```

**Наполнение базы знаний:**

```
GitHub API → docs/**/*.md
     → split_markdown()  (заголовки + перекрытие)
     → KbRepository.upsert_document()  (SHA-256 → пропуск неизменённых)
     → POST /files/v1/files                       (загрузка документа)
     → POST /assistants/v1/searchindexes/{id}/documents  (индексация)
```

**Почему есть локальный провайдер.** Это не «заглушка», а рабочий поиск:
если Yandex Cloud недоступен (или ключи не заданы), бот отвечает по той же
документации, взятой из PostgreSQL, и честно предупреждает пользователя.
Это делает демонстрацию устойчивой и позволяет тестам работать без облака.

### 2.4. Общий модуль — `bot/core/`

| Файл | Ответственность |
|---|---|
| `app.py` | `Application`: собирает БД, MAX-клиент, сервис и синхронизатор; маршрутизирует события MAX |
| `orchestrator.py` | `BotService`: обработка сообщения — команда или вопрос, история, вызов провайдера, сохранение ответа |
| `router.py` | `Command`, `detect_command()`, `Router` (права администратора) |

`BotService` не зависит от транспорта: его можно вызвать из webhook, из long
polling, из консоли (`python -m bot.main ask`) и из тестов.

---

## 3. Последовательность обработки вопроса

```
1. MAX → webhook/long polling → Update
2. Application.handle_update(update)
3. Application._handle_message() → IncomingContext
4. MaxClient.send_typing()                     «бот печатает…»
5. BotService.handle(context)
   5.1. detect_command(text) → команда? → _handle_command() → Reply
   5.2. иначе:
        MessageRepository.history(dialog, limit=HISTORY_DEPTH)   контекст
        AnswerProvider.answer(question, history)
            ├─ YandexAssistant (RAG)  — основной
            └─ LocalAssistant         — резерв при ошибке
        MessageRepository.add_user_message() / add_assistant_message()
6. MaxClient.send_message(recipient, reply.text)
7. MAX → пользователь
```

---

## 4. Обработка ошибок

| Ситуация | Поведение |
|---|---|
| Сеть недоступна при запросе к Yandex | 3 попытки с нарастающей паузой → резервный провайдер |
| Yandex вернул 4xx (кроме 429) | Сразу резервный провайдер |
| Ассистент не ответил за `YANDEX_RUN_TIMEOUT` | Ошибка → резервный провайдер |
| Ошибка записи в БД | Логируется, ответ пользователю всё равно отправляется |
| MAX вернул ошибку отправки | Логируется, бот продолжает работу |
| Неизвестное событие MAX | Игнорируется (логируется на уровне DEBUG) |
| Исключение в обработчике | Пользователь получает `ERROR_TEXT`, процесс не падает |

---

## 5. Конфигурация

```
.env  ──load_env()──►  os.environ  ──build_settings()──►  Settings (dataclass)
                                                             │
        ┌────────────────────┬───────────────────────┬────────┴─────────┐
        ▼                    ▼                       ▼                  ▼
   AppSettings        DatabaseSettings         MaxSettings      YandexSettings
                                                             KnowledgeBaseSettings
```

`Settings` — frozen dataclass: настройки нельзя случайно изменить во время
работы. `Settings.validate()` возвращает список проблем конфигурации
(используется командой `check`).

---

## 6. Расширение

| Что нужно | Где менять |
|---|---|
| Поддержать Telegram | новый пакет `bot/telegram/` с тем же `IncomingMessage`-подобным типом; `BotService` не меняется |
| Сменить LLM (GigaChat, локальная модель) | реализовать `AnswerProvider` в `bot/assistant/` |
| Добавить миграции | подключить Alembic к `bot/db/models.py` |
| Новый источник базы знаний | новый загрузчик вместо `HhDocsLoader` с тем же `fetch_documents()` |
| Новая команда | `Command` + `_ALIASES` в `bot/core/router.py` и ветка в `BotService._handle_command()` |