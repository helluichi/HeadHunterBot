"""Тесты модуля интеграции с БД: модели и репозитории."""

from __future__ import annotations

from bot.db.models import MessageRole, SyncStatus
from bot.db.repository import (
    KbChunkData,
    KbDocumentData,
    KbRepository,
    MessageRepository,
    UserProfile,
    UserRepository,
    sha256_of,
)
from bot.db.session import Database


def _profile(user_id: int = 1001) -> UserProfile:
    return UserProfile(
        max_user_id=user_id,
        username="dev",
        first_name="Иван",
        last_name="Петров",
        locale="ru",
    )


def test_user_upsert(database: Database) -> None:
    """Пользователь создаётся один раз и обновляется при повторе."""
    with database.session_scope() as session:
        users = UserRepository(session)
        first = users.get_or_create(_profile())
        first_id = first.id

        second = users.get_or_create(_profile())
        assert second.id == first_id
        assert users.count() == 1


def test_admin_flag_from_settings(database: Database) -> None:
    """ADMIN_MAX_USER_IDS делает пользователя администратором."""
    with database.session_scope() as session:
        user = UserRepository(session).get_or_create(_profile(555), admin_ids=("555",))
        assert user.is_admin is True


def test_dialog_and_history(database: Database) -> None:
    """Диалог создаётся один раз, история хранится в хронологическом порядке."""
    with database.session_scope() as session:
        users = UserRepository(session)
        messages = MessageRepository(session)
        user = users.get_or_create(_profile())

        dialog = messages.get_or_create_dialog(user, 9001)
        same_dialog = messages.get_or_create_dialog(user, 9001)
        assert dialog.id == same_dialog.id

        messages.add_user_message(dialog, "Как получить вакансии?")
        messages.add_assistant_message(
            dialog,
            "GET /vacancies",
            provider="local",
            latency_ms=42,
            sources=[{"title": "Вакансии", "path": "docs/vacancies.md", "url": "", "snippet": ""}],
        )

        history = messages.history(dialog, limit=10)
        assert [item.role for item in history] == [
            MessageRole.USER.value,
            MessageRole.ASSISTANT.value,
        ]
        assert history[1].sources is not None
        assert messages.count_for_dialog(dialog) == 2


def test_clear_dialog(database: Database) -> None:
    """Очистка истории удаляет сообщения диалога."""
    with database.session_scope() as session:
        users = UserRepository(session)
        messages = MessageRepository(session)
        user = users.get_or_create(_profile())
        dialog = messages.get_or_create_dialog(user, 9002)
        messages.add_user_message(dialog, "Вопрос")
        messages.add_assistant_message(dialog, "Ответ")

        removed = messages.clear_dialog(dialog)
        assert removed == 2
        assert messages.count_for_dialog(dialog) == 0


def _document(path: str, content: str, chunks: int = 2) -> KbDocumentData:
    return KbDocumentData(
        path=path,
        title="Документ",
        source_url=f"https://github.com/hhru/api/blob/master/{path}",
        content=content,
        chunks=[
            KbChunkData(ordinal=index, heading=f"Раздел {index}", content=f"{content} {index}")
            for index in range(chunks)
        ],
    )


def test_kb_upsert_and_dedup(database: Database) -> None:
    """Неизменённый документ не переиндексируется повторно."""
    with database.session_scope() as session:
        repository = KbRepository(session)
        document = _document("docs/vacancies.md", "Вакансии API")

        _, created = repository.upsert_document(document)
        _, updated_again = repository.upsert_document(document)

        assert created is True
        assert updated_again is False
        assert repository.stats()["documents"] == 1
        assert repository.stats()["chunks"] == 2


def test_kb_update_replaces_chunks(database: Database) -> None:
    """При изменении документа фрагменты пересоздаются."""
    with database.session_scope() as session:
        repository = KbRepository(session)
        repository.upsert_document(_document("docs/vacancies.md", "Версия 1", chunks=2))
        repository.upsert_document(_document("docs/vacancies.md", "Версия 2", chunks=3))

        document = repository.get_document("docs/vacancies.md")
        assert document is not None
        assert len(document.chunks) == 3
        assert repository.stats()["chunks"] == 3


def test_kb_delete_missing(database: Database) -> None:
    """Документы, исчезнувшие из источника, удаляются."""
    with database.session_scope() as session:
        repository = KbRepository(session)
        repository.upsert_document(_document("docs/a.md", "A"))
        repository.upsert_document(_document("docs/b.md", "B"))

        removed = repository.delete_missing_documents(["docs/a.md"])
        assert removed == 1
        assert [doc.path for doc in repository.all_documents()] == ["docs/a.md"]


def test_sync_run_journal(database: Database) -> None:
    """Журнал синхронизации фиксирует статус и метрики."""
    with database.session_scope() as session:
        repository = KbRepository(session)
        run = repository.start_sync_run()
        repository.finish_sync_run(
            run,
            status=SyncStatus.SUCCESS,
            documents_total=10,
            documents_updated=4,
            chunks_total=25,
        )
        last = repository.last_sync_run()

        assert last is not None
        assert last.status == SyncStatus.SUCCESS.value
        assert last.chunks_total == 25
        assert last.finished_at is not None


def test_sha256_of_is_stable() -> None:
    """Хеш содержимого детерминирован."""
    assert sha256_of("текст") == sha256_of("текст")
    assert sha256_of("текст") != sha256_of("другой текст")
