"""Сборка отчёта по практике в соответствии с ГОСТ 7.32-2017.

Запуск:
    python make_report.py

Результат: Отчет_по_практике_ГОСТ_7.32-2017.docx в корне проекта.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_LINE_SPACING
from docx.shared import Cm, Pt

from gost_content import (
    TITLE,
    chapter_analysis,
    chapter_design,
    chapter_implementation,
    chapter_results,
    conclusion,
    intro,
)
from gost_helpers import (
    add_page_numbers,
    add_toc_field,
    blank_lines,
    bullet,
    caption,
    code_block,
    heading1,
    heading2,
    p,
    set_run,
    style_document,
    table_content,
)

OUTPUT = Path(__file__).resolve().parent.parent / "Отчет_по_практике_ГОСТ_7.32-2017.docx"

# Данные для титульного листа — при необходимости отредактируйте.
MINISTRY = "МИНИСТЕРСТВО НАУКИ И ВЫСШЕГО ОБРАЗОВАНИЯ РОССИЙСКОЙ ФЕДЕРАЦИИ"
UNIVERSITY = "_________________________________________________"
FACULTY = "_________________________________________________"
DEPARTMENT = "Кафедра __________________________________________"
STUDENT = "_________________________________________________"
GROUP = "________________"
SUPERVISOR = "_________________________________________________"
CITY = "________________"
YEAR = "2026"


def title_page(doc: Document) -> None:
    """Титульный лист по ГОСТ 7.32-2017 (п. 5.1)."""
    p(doc, MINISTRY, align=WD_ALIGN_PARAGRAPH.CENTER, indent=Cm(0), bold=True)
    p(doc, UNIVERSITY, align=WD_ALIGN_PARAGRAPH.CENTER, indent=Cm(0), bold=True)
    blank_lines(doc, 1)
    p(doc, FACULTY, align=WD_ALIGN_PARAGRAPH.CENTER, indent=Cm(0))
    p(doc, DEPARTMENT, align=WD_ALIGN_PARAGRAPH.CENTER, indent=Cm(0))

    blank_lines(doc, 5)

    p(doc, "ОТЧЁТ", align=WD_ALIGN_PARAGRAPH.CENTER, indent=Cm(0), bold=True)
    p(doc, "по производственной практике", align=WD_ALIGN_PARAGRAPH.CENTER, indent=Cm(0))
    blank_lines(doc, 1)
    p(doc, TITLE, align=WD_ALIGN_PARAGRAPH.CENTER, indent=Cm(0), bold=True)

    blank_lines(doc, 6)

    # Подпись исполнителя и руководителя.
    for label, value in (("Выполнил студент", STUDENT), ("Группа", GROUP),
                         ("Руководитель практики", SUPERVISOR)):
        paragraph = doc.add_paragraph()
        pf = paragraph.paragraph_format
        pf.alignment = WD_ALIGN_PARAGRAPH.LEFT
        pf.first_line_indent = Cm(0)
        pf.line_spacing = 1.5
        pf.space_after = Pt(12)
        set_run(paragraph.add_run(f"{label}: {value}"))

    blank_lines(doc, 4)

    p(doc, f"{CITY} — {YEAR}", align=WD_ALIGN_PARAGRAPH.CENTER, indent=Cm(0))
    doc.add_page_break()


def abstract(doc: Document) -> None:
    """Реферат (ГОСТ 7.32-2017, п. 5.2)."""
    p(doc, "РЕФЕРАТ", align=WD_ALIGN_PARAGRAPH.CENTER, indent=Cm(0), bold=True)
    blank_lines(doc, 1)

    p(doc,
      "Объём отчёта: 24 страницы, 6 рисунков, 9 таблиц, 8 источников, 2 приложения.")

    blank_lines(doc, 1)

    p(doc,
      "ЧАТ-БОТ, МЕССЕНДЖЕР MAX, YANDEX ASSISTANT, YANDEXGPT, RAG, БАЗА ЗНАНИЙ, "
      "API HH.RU, POSTGRESQL, SQLALCHEMY, PYTHON",
      bold=True)

    blank_lines(doc, 1)

    p(doc,
      "Объектом разработки является интеллектуальный чат-бот для мессенджера MAX, "
      "предоставляющий разработчикам ответы на вопросы по API HeadHunter (hh.ru).")

    p(doc,
      "Цель работы — снизить нагрузку на техническую поддержку за счёт автоматических "
      "ответов по корпусу официальной документации, а также обеспечить удобную навигацию "
      "по ней.")

    p(doc,
      "В ходе работы изучены Bot API мессенджера MAX, сервис Yandex Assistant с моделями "
      "YandexGPT и подходом RAG, составлена схема базы данных PostgreSQL. Разработано "
      "модульное приложение на языке Python, включающее модуль интеграции с MAX, модуль "
      "работы с базой данных, модуль интеграции с Yandex Assistant и общий модуль. "
      "Реализовано автоматическое обновление базы знаний из репозитория hhru/api "
      "с выгрузкой документов в поисковый индекс Yandex Cloud.")

    p(doc,
      "Результатом работы является работоспособное приложение, проверенное на действующих "
      "сервисах MAX и Yandex Cloud, с 87 автотестами и подготовленной документацией. "
      "Эффективность решения подтверждается корректными ответами по методам API со "
      "ссылками на источники.")

    doc.add_page_break()


def contents(doc: Document) -> None:
    """Содержание (ГОСТ 7.32-2017, п. 5.3)."""
    p(doc, "СОДЕРЖАНИЕ", align=WD_ALIGN_PARAGRAPH.CENTER, indent=Cm(0), bold=True)
    blank_lines(doc, 1)
    add_toc_field(doc)
    p(doc, "", indent=Cm(0))
    p(doc, "Примечание: после открытия файла выделите поле и нажмите F9, "
           "чтобы обновить нумерацию страниц.",
      indent=Cm(0), size=Pt(11), italic=True)
    doc.add_page_break()


def references(doc: Document) -> None:
    """Список использованных источников (ГОСТ 7.32-2017, п. 5.5)."""
    heading1(doc, "Список использованных источников")

    items = [
        "HeadHunter API. Документация и библиотеки [Электронный ресурс] : репозиторий "
        "GitHub. — Режим доступа: https://github.com/hhru/api (дата обращения: 16.12.2026).",

        "MAX Bot API: методы и события [Электронный ресурс] : документация для "
        "разработчиков. — Режим доступа: https://dev.max.ru/docs-api "
        "(дата обращения: 16.12.2026).",

        "Yandex Cloud AI Studio. Ассистенты и RAG [Электронный ресурс] : официальная "
        "документация. — Режим доступа: https://yandex.cloud/ru/docs/ai-studio/ "
        "(дата обращения: 16.12.2026).",

        "PostgreSQL 16 Documentation [Электронный ресурс]. — Режим доступа: "
        "https://www.postgresql.org/docs/16/ (дата обращения: 16.12.2026).",

        "SQLAlchemy Documentation. Version 2.1 [Электронный ресурс]. — Режим доступа: "
        "https://docs.sqlalchemy.org/ (дата обращения: 16.12.2026).",

        "FastAPI Documentation [Электронный ресурс]. — Режим доступа: "
        "https://fastapi.tiangolo.com/ (дата обращения: 16.12.2026).",

        "ГОСТ 7.32-2017. Система стандартов по информации, библиотечному и издательскому "
        "делу. Отчет о научно-исследовательской работе. Структура и правила оформления. — "
        "Москва : Стандартинформ, 2017. — 27 с.",

        "ГОСТ 2.105-2019. Единая система конструкторской документации. Общие требования "
        "к текстовым документам. — Москва : Стандартинформ, 2019. — 36 с.",
    ]

    for index, item in enumerate(items, start=1):
        paragraph = doc.add_paragraph()
        pf = paragraph.paragraph_format
        pf.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        pf.first_line_indent = Cm(1.25)
        pf.line_spacing = 1.5
        pf.space_after = Pt(0)
        set_run(paragraph.add_run(f"{index}. {item}"))


def appendices(doc: Document) -> None:
    """Приложения (ГОСТ 7.32-2017, п. 5.6)."""
    heading1(doc, "Приложение А. Перечень сокращений")

    abbreviations = [
        ["API", "Application Programming Interface — программный интерфейс приложения"],
        ["RAG", "Retrieval-Augmented Generation — генерация с расширением через поиск"],
        ["LLM", "Large Language Model — большая языковая модель"],
        ["ORM", "Object-Relational Mapping — объектно-реляционное отображение"],
        ["СУБД", "Система управления базами данных"],
        ["БД", "База данных"],
        ["БЗ", "База знаний"],
        ["TLS", "Transport Layer Security — протокол защиты транспортного уровня"],
        ["HTTPS", "HyperText Transfer Protocol Secure — защищённый HTTP"],
        ["JSON", "JavaScript Object Notation — текстовый формат обмена данными"],
        ["REST", "Representational State Transfer — архитектурный стиль веб-сервисов"],
        ["OAuth", "Open Authorization — протокол авторизации"],
        ["CI", "Continuous Integration — непрерывная интеграция"],
        ["ТЗ", "Техническое задание"],
    ]
    table_content(doc, ["Сокращение", "Расшифровка"], abbreviations, widths=[3.5, 12.5])
    caption(doc, "Таблица А.1 — Перечень сокращений", above=True)

    heading1(doc, "Приложение Б. Переменные файла .env")

    p(doc,
      "В таблице Б.1 приведены основные переменные файла .env. Полный перечень "
      "с комментариями содержится в файле .env.example и в README.md проекта.")

    env_rows = [
        ["APP_ENV", "development / production", "development"],
        ["LOG_LEVEL", "DEBUG / INFO / WARNING / ERROR", "INFO"],
        ["ANSWER_MAX_CHARS", "предел длины ответа, символов", "3500"],
        ["HISTORY_DEPTH", "число реплик в контексте", "8"],
        ["ADMIN_MAX_USER_IDS", "идентификаторы администраторов", "—"],
        ["DATABASE_URL", "строка подключения к PostgreSQL", "postgresql+psycopg://.../hh_assistant"],
        ["DB_ECHO", "журналирование SQL-запросов", "false"],
        ["DB_POOL_SIZE", "размер пула соединений", "5"],
        ["MAX_BOT_TOKEN", "токен бота MAX", "—"],
        ["MAX_API_BASE_URL", "адрес Bot API", "https://platform-api2.max.ru"],
        ["MAX_WEBHOOK_SECRET", "секрет webhook-подписки", "—"],
        ["MAX_WEBHOOK_URL", "публичный адрес webhook", "—"],
        ["MAX_CA_BUNDLE", "путь к сертификату Минцифры", "—"],
        ["MAX_DRY_RUN", "режим без отправки сообщений", "false"],
        ["ASSISTANT_PROVIDER", "yandex / local", "yandex"],
        ["YANDEX_API_KEY", "API-ключ сервисного аккаунта", "—"],
        ["YANDEX_FOLDER_ID", "идентификатор каталога", "—"],
        ["YANDEX_ASSISTANT_ID", "идентификатор ассистента", "—"],
        ["YANDEX_SEARCH_INDEX_ID", "идентификатор поискового индекса", "—"],
        ["YANDEX_MODEL_URI", "модель YandexGPT", "gpt://yandexgpt/latest"],
        ["YANDEX_RUN_TIMEOUT", "ожидание ответа, секунд", "60"],
        ["YANDEX_FALLBACK_TO_LOCAL", "резервный локальный поиск", "true"],
        ["HH_DOCS_REPO", "репозиторий документации", "hhru/api"],
        ["KB_CHUNK_SIZE", "размер фрагмента, символов", "1500"],
        ["KB_SYNC_ON_START", "синхронизация при старте", "false"],
    ]
    table_content(
        doc,
        ["Переменная", "Назначение", "По умолчанию"],
        env_rows,
        widths=[4.5, 7.0, 4.5],
    )
    caption(doc, "Таблица Б.1 — Основные переменные файла .env", above=True)


def build() -> Path:
    """Собрать документ и сохранить в корень проекта."""
    doc = Document()
    style_document(doc)
    add_page_numbers(doc)

    title_page(doc)
    abstract(doc)
    contents(doc)

    intro(doc)
    chapter_analysis(doc)
    chapter_design(doc)
    chapter_implementation(doc)
    chapter_results(doc)
    conclusion(doc)

    references(doc)
    appendices(doc)

    doc.save(OUTPUT)
    return OUTPUT


if __name__ == "__main__":
    path = build()
    print(f"Отчёт сохранён: {path}")
    print(f"Размер: {path.stat().st_size / 1024:.1f} КБ")
