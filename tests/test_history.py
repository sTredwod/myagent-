from pathlib import Path

from hardware_doctor.core.history import ChatHistoryStore


def test_chat_history_persists_and_loads_in_order(tmp_path: Path) -> None:
    store = ChatHistoryStore(tmp_path / "history.sqlite3")
    user_timestamp = store.append("user", "Привет")
    assistant_timestamp = store.append("assistant", "Здравствуйте", ("get_system_overview",), "Think")

    messages = store.load()

    assert [item["role"] for item in messages] == ["user", "assistant"]
    assert messages[0]["content"] == "Привет"
    assert messages[0]["created_at"] == user_timestamp
    assert messages[1]["created_at"] == assistant_timestamp
    assert messages[1]["tools_used"] == ("get_system_overview",)
    assert messages[1]["mode_label"] == "Think"


def test_chat_history_clear(tmp_path: Path) -> None:
    store = ChatHistoryStore(tmp_path / "history.sqlite3")
    store.append("user", "Тест")
    store.clear()

    assert store.load() == []
