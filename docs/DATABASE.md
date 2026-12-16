# Описание базы данных

СУБД: **PostgreSQL** (устанавливается через pgAdmin).
Фреймворк: **SQLAlchemy 2.x** (ORM + пул соединений), драйвер **psycopg 3**.

Схема создаётся автоматически при старте (`Base.metadata.create_all`) или
командой `python -m scripts.init_db`.

---

## Таблицы

### `users` — пользователи MAX

| Поле | Тип | Описание |
|---|---|---|
| `id` | integer PK | Внутренний идентификатор |
| `max_user_id` | bigint UNIQUE NOT NULL | ID пользователя в MAX |
| `username` | varchar(255) | Никнейм |
| `first_name`, `last_name` | varchar(255) | Имя и фамилия |
| `locale` | varchar(16) | Язык пользователя (`ru`, `en`) |
| `is_admin` | boolean | Доступ к `/stats` и `/sync` |
| `last_seen_at` | timestamptz | Время последней активности |
| `total_requests` | integer | Сколько раз обращался к боту |
| `created_at`, `updated_at` | timestamptz | Служебные метки |

### `dialogs` — диалоги (чаты)

| Поле | Тип | Описание |
|---|---|---|
| `id` | integer PK | Идентификатор |
| `max_chat_id` | bigint UNIQUE NOT NULL | ID чата в MAX |
| `chat_type` | varchar(32) | `dialog`, `chat`, `channel` |
| `title` | varchar(255) | Название чата |
| `user_id` | integer FK → `users.id` | Владелец диалога |
| `last_activity_at` | timestamptz | Время последнего сообщения |

### `messages` — история взаимодействий

| Поле | Тип | Описание |
|---|---|---|
| `id` | integer PK | Идентификатор |
| `dialog_id` | integer FK → `dialogs.id` | Диалог |
| `user_id` | integer FK → `users.id` | Автор |
| `role` | varchar(16) | `user`, `assistant`, `system` |
| `text` | text | Текст сообщения |
| `sources` | json | Источники ответа (разделы документации) |
| `provider` | varchar(32) | `yandex`, `local`, `system` |
| `latency_ms` | integer | Время ответа, мс |
| `prompt_tokens`, `completion_tokens` | integer | Токены LLM |
| `error` | text | Текст ошибки, если была |
| `created_at` | timestamptz | Время сообщения |

Индекс: `ix_messages_dialog_created (dialog_id, created_at)` — ускоряет
выборку истории диалога.

### `kb_documents` — документы базы знаний

| Поле | Тип | Описание |
|---|---|---|
| `id` | integer PK | Идентификатор |
| `path` | varchar(512) UNIQUE | Путь в репозитории, `docs/vacancies.md` |
| `title` | varchar(512) | Заголовок документа |
| `source_url` | varchar(1024) | Ссылка на GitHub |
| `content_hash` | varchar(64) | SHA-256 содержимого |
| `size_bytes` | integer | Размер в байтах |
| `yandex_file_id` | varchar(128) | ID файла в Yandex Cloud |
| `created_at`, `updated_at` | timestamptz | Метки |

### `kb_chunks` — фрагменты документов

| Поле | Тип | Описание |
|---|---|---|
| `id` | integer PK | Идентификатор |
| `document_id` | integer FK → `kb_documents.id` | Документ |
| `ordinal` | integer | Порядковый номер фрагмента |
| `heading` | varchar(512) | Заголовок раздела |
| `content` | text | Текст фрагмента |
| `content_hash` | varchar(64) | SHA-256 фрагмента |
| `token_estimate` | integer | Оценка числа токенов |

### `kb_sync_runs` — журнал синхронизаций

| Поле | Тип | Описание |
|---|---|---|
| `id` | integer PK | Идентификатор |
| `status` | varchar(16) | `running`, `success`, `failed` |
| `started_at`, `finished_at` | timestamptz | Время запуска и завершения |
| `documents_total` | integer | Сколько документов обработано |
| `documents_updated` | integer | Сколько изменилось |
| `chunks_total` | integer | Сколько фрагментов |
| `error` | text | Текст ошибки |

---

## Связи

```
users 1 ── N dialogs 1 ── N messages
kb_documents 1 ── N kb_chunks
```

Удаление пользователя каскадно удаляет его диалоги и сообщения
(`ON DELETE CASCADE`). Удаление документа удаляет его фрагменты.

---

## Примеры запросов

Последние вопросы пользователей:

```sql
SELECT u.max_user_id, m.role, left(m.text, 80) AS text, m.created_at
FROM messages m
JOIN users u ON u.id = m.user_id
WHERE m.role = 'user'
ORDER BY m.id DESC
LIMIT 20;
```

Самые активные пользователи:

```sql
SELECT max_user_id, username, total_requests
FROM users
ORDER BY total_requests DESC
LIMIT 10;
```

Статистика по базе знаний:

```sql
SELECT count(*) AS documents FROM kb_documents;
SELECT count(*) AS chunks, sum(token_estimate) AS tokens FROM kb_chunks;
SELECT status, started_at, documents_updated, chunks_total FROM kb_sync_runs
ORDER BY id DESC LIMIT 5;
```

Самые цитируемые документы:

```sql
SELECT d.path, count(*) AS citations
FROM messages m
CROSS JOIN LATERAL json_array_elements(COALESCE(m.sources, '[]'::json)) AS s
JOIN kb_documents d ON d.path = s->>'path'
GROUP BY d.path
ORDER BY citations DESC
LIMIT 10;
```

---

## Резервное копирование

```bat
pg_dump -U postgres -d hh_assistant -F c -f backup_hh_assistant.dump
```

Восстановление:

```bat
pg_restore -U postgres -d hh_assistant --clean backup_hh_assistant.dump
```