# 🤖 Чат-бот MAX на базе Yandex Assistant для документации API HH.ru

Интеллектуальный чат-бот для мессенджера **MAX**, который отвечает на вопросы
разработчиков по **API HeadHunter (hh.ru)**. Бот работает с базой знаний
(документация репозитория [`hhru/api`](https://github.com/hhru/api), папка `docs`),
понимает вопросы на естественном языке и выдаёт ответы со ссылками на разделы
документации.

> **Статус репозитория:** проект подготовлен локально и **не публиковался на
> GitHub** по просьбе автора. Инструкция по публикации — в разделе
> [«Публикация на GitHub»](#публикация-на-github-опционально).

---

## Содержание

1. [Возможности](#возможности)
2. [Архитектура](#архитектура)
3. [Структура проекта](#структура-проекта)
4. [Быстрый старт (Windows)](#быстрый-старт-windows)
5. [Файл `.env`: все переменные](#файл-env-все-переменные)
6. [Установка PostgreSQL через pgAdmin](#установка-postgresql-через-pgadmin)
7. [Настройка Yandex Assistant (RAG)](#настройка-yandex-assistant-rag)
8. [Настройка бота в MAX](#настройка-бота-в-max)
9. [Запуск бота](#запуск-бота)
10. [База знаний: как обновляется](#база-знаний-как-обновляется)
11. [Команды бота](#команды-бота)
12. [Тесты](#тесты)
13. [Видео-демонстрация](#видео-демонстрация)
14. [Публикация на GitHub (опционально)](#публикация-на-github-опционально)
15. [Частые проблемы](#частые-проблемы)

---

## Возможности

| Возможность | Реализация |
|---|---|
| Ответы на вопросы по API HH.ru | Yandex Assistant + YandexGPT 5, RAG по поисковому индексу |
| Работа в мессенджере MAX | MAX Bot API (`platform-api2.max.ru`), webhook и long polling |
| История диалога и контекст | PostgreSQL + SQLAlchemy 2.x |
| Поиск по документации | Нарезка markdown на фрагменты + локальный BM25-поиск (резерв) |
| Автообновление базы знаний | Скачивание `docs/*.md` из `hhru/api` → БД → поисковый индекс Yandex |
| Команды бота | `/start`, `/help`, `/about`, `/reset`, `/sources`, `/stats`, `/sync` |
| Отказоустойчивость | При недоступности Yandex Cloud — ответ по локальной копии документации |
| Тесты | 55 автотестов (pytest), без обращения к внешним сервисам |

---

## Архитектура

Проект построен по модульному принципу, как требует задание. Модули общаются
только через публичные интерфейсы и не знают деталей реализации друг друга.

```
                    ┌──────────────────────────────────────────┐
                    │        Модуль интеграции с MAX           │
                    │  bot/max/  (client, models, polling)     │
                    │  bot/web/  (webhook-сервер FastAPI)      │
                    └───────────────┬──────────────────────────┘
                                    │ IncomingMessage / Reply
                    ┌───────────────▼──────────────────────────┐
                    │            ОБЩИЙ МОДУЛЬ                  │
                    │  bot/core/ (app, orchestrator, router)   │
                    │  BotService: команды + обработка вопроса │
                    └───────┬───────────────────────┬──────────┘
                            │                       │
        ┌───────────────────▼─────────┐   ┌─────────▼──────────────────┐
        │  Модуль работы с БД         │   │  Модуль Yandex Assistant   │
        │  bot/db/ (models,            │   │  bot/assistant/            │
        │  repository, session)        │   │  (yandex, kb, local)       │
        │  PostgreSQL + SQLAlchemy     │   │  RAG + YandexGPT 5         │
        └──────────────────────────────┘   └────────────────────────────┘
```

**Поток обработки сообщения:**

```
MAX → bot/web (webhook) или bot/max/polling
    → bot/core/app.Application.handle_update()
    → bot/core/orchestrator.BotService.handle()
        ├─ команда? → bot/core/router → ответ
        └─ вопрос   → UserRepository / MessageRepository (история)
                    → AnswerProvider.answer()  (Yandex Assistant или local)
                    → MessageRepository (сохранение ответа и источников)
    → MaxClient.send_message() → MAX
```

Подробнее — в [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md).

---

## Структура проекта

```
hh_assistant_bot/
├── bot/
│   ├── __init__.py
│   ├── __main__.py             # python -m bot
│   ├── main.py                 # python -m bot.main (run|poll|sync|check|ask)
│   ├── config.py               # load_env() + все настройки из .env
│   │
│   ├── max/                    # ── МОДУЛЬ ИНТЕГРАЦИИ С MAX ──
│   │   ├── client.py           # HTTP-клиент Bot API (отправка, long polling)
│   │   ├── models.py           # разбор Update / Message / Callback
│   │   └── polling.py          # режим long polling (разработка)
│   │
│   ├── db/                     # ── МОДУЛЬ ИНТЕГРАЦИИ С БД ──
│   │   ├── models.py           # ORM: User, Dialog, Message, KbDocument, ...
│   │   ├── repository.py       # все функции доступа к БД
│   │   └── session.py          # подключение к PostgreSQL, сессии
│   │
│   ├── assistant/              # ── МОДУЛЬ YANDEX ASSISTANT ──
│   │   ├── yandex.py           # ассистент + загрузка в поисковый индекс
│   │   ├── kb.py               # скачивание документации и нарезка на фрагменты
│   │   ├── local.py            # резервный поиск по локальной копии docs
│   │   ├── base.py             # общие типы Answer / Source / протокол
│   │   └── prompts.py          # инструкция ассистента и тексты бота
│   │
│   ├── core/                   # ── ОБЩИЙ МОДУЛЬ ──
│   │   ├── app.py              # соединение всех модулей
│   │   ├── orchestrator.py     # бизнес-логика обработки сообщения
│   │   └── router.py           # команды и права доступа
│   │
│   ├── services/cli.py         # команды run / poll / sync / check / ask
│   └── web/app.py              # webhook-сервер (FastAPI)
│
├── scripts/
│   ├── demo.py                 # демонстрация ответов без мессенджера
│   └── init_db.py              # создание базы и таблиц PostgreSQL
│
├── tests/                      # 55 автотестов
├── docs/                       # архитектура, скрипт видео, настройка ассистента
├── requirements.txt            # все библиотеки для работы приложения
├── requirements-dev.txt        # библиотеки для тестов
├── .env.example                # шаблон секретных данных (копируется в .env)
├── .gitignore                  # исключения: .env, .venv, кеши, логи
└── README.md
```

---

## Быстрый старт (Windows)

### 1. Python и виртуальное окружение

Нужен **Python 3.11+** (проверено на 3.12–3.15).

```bat
cd hh_assistant_bot
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

### 2. Файл с секретами

```bat
copy .env.example .env
notepad .env
```

Заполните как минимум `DATABASE_URL` и `MAX_BOT_TOKEN`
(подробное описание всех полей — [ниже](#файл-env-все-переменные)).

### 3. PostgreSQL

Установите PostgreSQL через pgAdmin (см.
[инструкцию](#установка-postgresql-через-pgadmin)) и создайте базу:

```bat
python -m scripts.init_db
```

### 4. База знаний

```bat
python -m bot.main sync
```

Скрипт скачает 27 markdown-файлов из `hhru/api`, нарежет их на ~155 фрагментов
и (если заданы ключи Yandex) выгрузит в поисковый индекс.

### 5. Запуск бота

```bat
python -m bot.main poll     :: long polling — для разработки и демонстрации
python -m bot.main run      :: webhook-сервер на порту 8443 — для production
```

### 6. Проверка без мессенджера

```bat
python -m bot.main check    :: проверить настройки, БД, MAX, провайдера
python -m scripts.demo      :: задать вопросы и увидеть ответы в консоли
```

---

## Файл `.env`: все переменные

Все «секретные» данные хранятся только в `.env`. Файл **не коммитится**
(исключён в `.gitignore`), в репозитории лежит только шаблон `.env.example`.
Загружается в программу функцией `load_env()` из `bot/config.py`:

```python
def load_env(path=None, *, override=False) -> dict[str, str]:
    """Загрузить переменные из .env-файла в окружение процесса."""
```

Вызывается автоматически при старте: `bot/config.py::init_settings()`.

### 1. Приложение

| Переменная | Обязательна | По умолчанию | Описание |
|---|---|---|---|
| `APP_ENV` | нет | `development` | Окружение: `development` или `production` |
| `LOG_LEVEL` | нет | `INFO` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |
| `ANSWER_MAX_CHARS` | нет | `3500` | Ограничение длины ответа (лимит MAX — 4000) |
| `HISTORY_DEPTH` | нет | `8` | Сколько последних реплик передавать в LLM как контекст |
| `ADMIN_MAX_USER_IDS` | нет | — | ID администраторов через запятую; им доступны `/stats` и `/sync` |

### 2. База данных PostgreSQL

| Переменная | Обязательна | По умолчанию | Описание |
|---|---|---|---|
| `DATABASE_URL` | **да** | — | Строка подключения `postgresql+psycopg://ПОЛЬЗОВАТЕЛЬ:ПАРОЛЬ@ХОСТ:ПОРТ/БАЗА` |
| `DB_ECHO` | нет | `false` | Выводить SQL-запросы в лог (отладка) |
| `DB_POOL_SIZE` | нет | `5` | Размер пула соединений SQLAlchemy |
| `DB_MAX_OVERFLOW` | нет | `10` | Дополнительные соединения сверх пула |

### 3. MAX Bot API

| Переменная | Обязательна | По умолчанию | Описание |
|---|---|---|---|
| `MAX_BOT_TOKEN` | **да** | — | Токен бота из [business.max.ru](https://business.max.ru/self) → «Чат-боты» → «Настройки» |
| `MAX_API_BASE_URL` | нет | `https://platform-api2.max.ru` | Базовый адрес Bot API |
| `MAX_REQUEST_TIMEOUT` | нет | `30` | Таймаут обычных запросов, секунды |
| `MAX_POLL_TIMEOUT` | нет | `30` | Таймаут long polling, секунды |
| `MAX_POLL_LIMIT` | нет | `100` | Размер пачки событий в long polling |
| `MAX_WEBHOOK_SECRET` | для webhook | — | Секрет подписки (5–256 символов, `A-Za-z0-9_-`) |
| `MAX_WEBHOOK_URL` | для webhook | — | Публичный HTTPS-адрес, например `https://bot.example.com/webhook/max` |
| `MAX_CA_BUNDLE` | нет | — | Путь к PEM-сертификату Минцифры для `platform-api2.max.ru` |
| `MAX_DRY_RUN` | нет | `false` | `true` — не отправлять сообщения, только писать в лог |

### 4. Yandex Cloud AI Studio

| Переменная | Обязательна | По умолчанию | Описание |
|---|---|---|---|
| `ASSISTANT_PROVIDER` | нет | `yandex` | `yandex` — ассистент; `local` — только локальный поиск |
| `YANDEX_API_KEY` | для `yandex` | — | API-ключ сервисного аккаунта (роль `ai.assistants.editor`) |
| `YANDEX_FOLDER_ID` | для `yandex` | — | Идентификатор каталога Yandex Cloud |
| `YANDEX_ASSISTANT_ID` | для `yandex` | — | ID ассистента, созданного в AI Studio |
| `YANDEX_SEARCH_INDEX_ID` | нет | — | ID поискового индекса; пусто — создастся автоматически при `sync` |
| `YANDEX_SEARCH_INDEX_NAME` | нет | `hh-api-docs` | Имя создаваемого индекса |
| `YANDEX_MODEL_URI` | нет | `gpt://yandexgpt/latest` | Модель YandexGPT для ассистента |
| `YANDEX_API_BASE_URL` | нет | `https://llm.api.cloud.yandex.net` | База REST API |
| `YANDEX_RUN_TIMEOUT` | нет | `60` | Ожидание ответа ассистента, секунды |
| `YANDEX_POLL_INTERVAL` | нет | `1.0` | Интервал опроса статуса запуска, секунды |
| `YANDEX_TOP_K` | нет | `5` | Сколько источников показывать |
| `YANDEX_FALLBACK_TO_LOCAL` | нет | `true` | Отвечать локальным поиском, если Yandex недоступен |

### 5. База знаний (документация HH.ru)

| Переменная | Обязательна | По умолчанию | Описание |
|---|---|---|---|
| `HH_DOCS_REPO` | нет | `hhru/api` | Репозиторий с документацией |
| `HH_DOCS_REF` | нет | `master` | Ветка или тег |
| `HH_DOCS_PATH` | нет | `docs` | Папка с markdown-файлами |
| `HH_DOCS_DIR` | нет | `data/hh_docs` | Локальная папка для копии документации |
| `KB_CHUNK_SIZE` | нет | `1500` | Размер фрагмента при нарезке, символы |
| `KB_CHUNK_OVERLAP` | нет | `200` | Перекрытие соседних фрагментов |
| `KB_MIN_CHUNK_SIZE` | нет | `120` | Фрагменты короче приклеиваются к предыдущему |
| `KB_MAX_DOCS` | нет | `0` | Ограничение числа документов (`0` — без ограничения) |
| `KB_SYNC_ON_START` | нет | `false` | Обновлять базу знаний при старте бота |
| `KB_REQUEST_TIMEOUT` | нет | `30` | Таймаут скачивания одного файла, секунды |
| `KB_CONCURRENCY` | нет | `8` | Число параллельных загрузок |

### Пример заполнения `.env`

```dotenv
# --- Приложение ---
APP_ENV=development
LOG_LEVEL=INFO
ANSWER_MAX_CHARS=3500
HISTORY_DEPTH=8
ADMIN_MAX_USER_IDS=123456789

# --- PostgreSQL ---
DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/hh_assistant
DB_ECHO=false
DB_POOL_SIZE=5
DB_MAX_OVERFLOW=10

# --- MAX ---
MAX_BOT_TOKEN=eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.пример.токена
MAX_API_BASE_URL=https://platform-api2.max.ru
MAX_REQUEST_TIMEOUT=30
MAX_POLL_TIMEOUT=30
MAX_POLL_LIMIT=100
MAX_WEBHOOK_SECRET=hh-assistant-secret
MAX_WEBHOOK_URL=https://example.ngrok-free.app/webhook/max
MAX_CA_BUNDLE=
MAX_DRY_RUN=false

# --- Yandex Cloud AI Studio ---
ASSISTANT_PROVIDER=yandex
YANDEX_API_KEY=AQVNxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx
YANDEX_FOLDER_ID=b1g0abcdefghijklmnop
YANDEX_ASSISTANT_ID=fvt1abcdefghijklmnopqrst
YANDEX_SEARCH_INDEX_ID=
YANDEX_SEARCH_INDEX_NAME=hh-api-docs
YANDEX_MODEL_URI=gpt://yandexgpt/latest
YANDEX_API_BASE_URL=https://llm.api.cloud.yandex.net
YANDEX_RUN_TIMEOUT=60
YANDEX_POLL_INTERVAL=1.0
YANDEX_TOP_K=5
YANDEX_FALLBACK_TO_LOCAL=true

# --- База знаний ---
HH_DOCS_REPO=hhru/api
HH_DOCS_REF=master
HH_DOCS_PATH=docs
HH_DOCS_DIR=data/hh_docs
KB_CHUNK_SIZE=1500
KB_CHUNK_OVERLAP=200
KB_MIN_CHUNK_SIZE=120
KB_MAX_DOCS=0
KB_SYNC_ON_START=false
KB_REQUEST_TIMEOUT=30
KB_CONCURRENCY=8
```

---

## Установка PostgreSQL через pgAdmin

1. Скачайте установщик с [postgresql.org/download/windows](https://www.postgresql.org/download/windows/).
2. Запустите установщик, задайте пароль суперпользователя `postgres`
   (запомните его — он попадёт в `DATABASE_URL`).
3. Оставьте порт `5432`, установите компонент **pgAdmin 4**.
4. Откройте **pgAdmin 4** → `Servers` → `PostgreSQL` → введите пароль.
5. Правый клик по `Databases` → **Create** → **Database**…
   - *Database*: `hh_assistant`
   - *Owner*: `postgres`
   - **Save**
6. Пропишите строку подключения в `.env`:

   ```dotenv
   DATABASE_URL=postgresql+psycopg://postgres:ВАШ_ПАРОЛЬ@localhost:5432/hh_assistant
   ```

7. Создайте таблицы:

   ```bat
   python -m scripts.init_db
   ```

Драйвер `psycopg` (psycopg 3) уже указан в `requirements.txt` — отдельно
устанавливать его не нужно.

---

## Настройка Yandex Assistant (RAG)

Пошаговая инструкция со скриншот-описанием — в
[`docs/yandex_assistant_setup.md`](docs/yandex_assistant_setup.md).
Кратко:

1. В [Yandex Cloud](https://console.cloud.yandex.ru/) создайте каталог (folder).
2. Включите сервис **AI Studio** и создайте **сервисный аккаунт** с ролью
   `ai.assistants.editor` и `ai.viewer`.
3. Создайте **API-ключ** сервисного аккаунта → значение в `YANDEX_API_KEY`.
4. В AI Studio создайте **поисковый индекс** типа *текстовый* — или оставьте
   `YANDEX_SEARCH_INDEX_ID` пустым: бот создаст индекс сам при `sync`.
5. Создайте **ассистента**:
   - модель — YandexGPT 5 (`gpt://<folder_id>/yandexgpt/latest`);
   - инструмент — **Search index** (созданный выше);
   - инструкция — текст из `bot/assistant/prompts.py::SYSTEM_PROMPT`
     (также печатается командой `python -m bot.main check`);
   - ID ассистента → `YANDEX_ASSISTANT_ID`.
6. Заполните `YANDEX_API_KEY`, `YANDEX_FOLDER_ID`, `YANDEX_ASSISTANT_ID`
   и выполните `python -m bot.main sync`.

---

## Настройка бота в MAX

1. Откройте [business.max.ru/self](https://business.max.ru/self) под аккаунтом
   организации (или мини-приложение «MAX для бизнеса»).
2. Раздел **«Чат-боты»** → **«Создать бота»**: имя, описание, аватар.
3. **«⋮»** → **«Настройки»** → скопируйте **токен** → `MAX_BOT_TOKEN`.
4. Для webhook-режима нужен публичный HTTPS на порту **443**
   (например, через `ngrok http 8443` — только для теста):
   `MAX_WEBHOOK_URL=https://<домен>/webhook/max`.
   Бот подписывается на события автоматически при старте (`POST /subscriptions`).
5. Для long polling публичный адрес не нужен — просто `python -m bot.main poll`.

---

## Запуск бота

| Команда | Назначение |
|---|---|
| `python -m bot.main check` | Проверить настройки, БД, MAX и выбранного провайдера |
| `python -m bot.main sync` | Скачать документацию hhru/api и обновить базу знаний |
| `python -m bot.main poll` | Запустить бота через long polling (разработка) |
| `python -m bot.main run` | Запустить webhook-сервер на порту 8443 (production) |
| `python -m bot.main ask "вопрос"` | Задать один вопрос из консоли |
| `python -m scripts.demo` | Демонстрация ответов без мессенджера |
| `python -m scripts.init_db` | Создать базу и таблицы PostgreSQL |

Пример `.env` минимальной конфигурации для проверки без ключей:

```dotenv
DATABASE_URL=sqlite+pysqlite:///./data/smoke.db   # только для локальной проверки
MAX_DRY_RUN=true
ASSISTANT_PROVIDER=local
```

---

## База знаний: как обновляется

1. `HhDocsLoader` получает дерево репозитория через GitHub API и скачивает
   все `docs/**/*.md` (27 файлов, ~155 фрагментов).
2. `split_markdown()` режет документ по заголовкам `#`/`##`/`###`, длинные
   секции дробит по абзацам с перекрытием, короткие — приклеивает.
3. `KbRepository.upsert_document()` сравнивает SHA-256 содержимого:
   **неизменённые документы не переиндексируются** (повторный `sync` занимает
   доли секунды).
4. Если заданы ключи Yandex, изменённые документы загружаются в облако
   (`POST /files/v1/files`) и добавляются в поисковый индекс
   (`/assistants/v1/searchindexes/{id}/documents`).
5. Удалённые из репозитория документы удаляются и из БД.

Обновление запускается:

* вручную — `python -m bot.main sync`;
* командой администратора `/sync` в чате;
* автоматически при старте — `KB_SYNC_ON_START=true`.

---

## Команды бота

| Команда | Описание |
|---|---|
| `/start` | Приветствие и краткая инструкция |
| `/help` | Как пользоваться ботом |
| `/about` | О проекте и технологиях |
| `/reset` | Очистить историю диалога |
| `/sources` | Источники последнего ответа |
| `/stats` | Статистика (только администратор) |
| `/sync` | Обновить базу знаний (только администратор) |

---

## Тесты

```bat
pip install -r requirements-dev.txt
pytest
```

```
55 passed
```

Покрытие:

* `tests/test_config.py` — загрузка `.env`, значения по умолчанию, валидация;
* `tests/test_database.py` — модели и репозитории (upsert, история, журнал);
* `tests/test_knowledge_base.py` — нарезка markdown, синхронизация, идемпотентность;
* `tests/test_max_integration.py` — разбор событий MAX, HTTP-клиент, разбиение
  длинных сообщений;
* `tests/test_orchestrator.py` — команды, локальный поиск, резервный провайдер,
  сохранение истории;
* `tests/test_webhook.py` — webhook-сервер (секрет, health, валидация).

Тесты работают на SQLite в памяти и **не требуют** ни PostgreSQL, ни ключей
Yandex Cloud, ни токена MAX.

---

## Видео-демонстрация

Сценарий записи (что и в каком порядке показывать) — в
[`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md). Кратко:

1. Структура проекта и `.env` (без показа секретов).
2. `python -m bot.main check` — все сервисы доступны.
3. `python -m bot.main sync` — база знаний обновляется из репозитория.
4. Диалог с ботом в MAX: приветствие, 3–4 вопроса по API, `/sources`, `/reset`.
5. Таблица `messages` в pgAdmin — история взаимодействий сохраняется.
6. `pytest` — 55 тестов проходят.

---

## Публикация на GitHub (опционально)

Публикация **не выполнялась** — проект остаётся локальным. Когда понадобится:

```bat
git init
git add .
git status          :: убедиться, что .env и .venv НЕ в списке
git commit -m "Чат-бот MAX на базе Yandex Assistant для API HH.ru"
git branch -M main
git remote add origin https://github.com/<ваш-логин>/hh-assistant-bot.git
git push -u origin main
```

Перед публикацией проверьте:

* `.env` отсутствует в `git status` (он в `.gitignore`);
* в репозитории только исходный код, тесты, документация и `requirements.txt`;
* в README добавлена ссылка на репозиторий;
* секреты не попали в историю коммитов.

---

## Частые проблемы

| Симптом | Причина и решение |
|---|---|
| `Не задан DATABASE_URL` | Не создан `.env` или скопирован только `.env.example` |
| `connection refused` к PostgreSQL | Служба PostgreSQL не запущена; проверьте порт 5432 в pgAdmin |
| `password authentication failed` | Неверный пароль в `DATABASE_URL` |
| `MAX API 401` | Просрочен или неверен `MAX_BOT_TOKEN` |
| `SSL: CERTIFICATE_VERIFY_FAILED` для MAX | Укажите `MAX_CA_BUNDLE` с корневым сертификатом Минцифры |
| Бот отвечает «отвечаю по локальной копии документации» | Yandex Cloud недоступен или не заданы ключи — это штатный резерв |
| База знаний пуста | Выполните `python -m bot.main sync` |
| `UnicodeEncodeError` в консоли Windows | `chcp 65001` или `set PYTHONUTF8=1` |

---

## Используемые технологии

* **Python 3.11+**, asyncio
* **MAX Bot API** (`platform-api2.max.ru`)
* **Yandex Cloud AI Studio**: Yandex Assistant, YandexGPT 5, поисковый индекс (RAG)
* **PostgreSQL** + **SQLAlchemy 2.x** + **psycopg 3**
* **FastAPI** + **Uvicorn** (webhook-сервер)
* **httpx** (HTTP-клиент), **python-dotenv** (`.env`), **pytest** (тесты)

---

## Лицензия и источники

* Документация API HH.ru: [github.com/hhru/api](https://github.com/hhru/api)
* Документация MAX Bot API: [dev.max.ru/docs-api](https://dev.max.ru/docs-api)
* Документация Yandex AI Studio: [yandex.cloud/ru/docs/ai-studio](https://yandex.cloud/ru/docs/ai-studio/)#   H e a d H u n t e r B o t  
 #   H e a d H u n t e r B o t  
 