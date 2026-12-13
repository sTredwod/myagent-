from pathlib import Path

from hardware_doctor.rag.store import (
    RAGStore,
    chunk_text,
    cosine_similarity,
    extract_document,
)


def test_chunk_text_keeps_content_and_uses_overlap() -> None:
    text = ("Проверка температуры видеокарты. " * 100).strip()
    chunks = chunk_text(text, chunk_size=400, overlap=60)

    assert len(chunks) > 1
    assert all(chunks)
    assert chunks[0][:40] == text[:40]
    assert any(chunks[index][-30:] in chunks[index + 1][:100] for index in range(len(chunks) - 1))


def test_chunk_text_empty_and_short_input() -> None:
    assert chunk_text("  \n ") == []
    assert chunk_text("Короткий текст") == ["Короткий текст"]


def test_cosine_similarity() -> None:
    assert cosine_similarity([1.0, 0.0], [1.0, 0.0]) == 1.0
    assert cosine_similarity([1.0, 0.0], [0.0, 1.0]) == 0.0
    assert cosine_similarity([1.0], [1.0, 2.0]) == 0.0


def test_extract_txt_with_utf8_normalizes_windows_line_endings(tmp_path: Path) -> None:
    source = tmp_path / "manual.txt"
    # Write explicit CRLF bytes so this test behaves identically on every OS.
    source.write_bytes("RTX 5070 temperature limit\r\nGPU fan curve".encode("utf-8"))

    pages = extract_document(source)

    assert pages == [(None, "RTX 5070 temperature limit\nGPU fan curve")]


def test_extract_txt_normalizes_legacy_mac_line_endings(tmp_path: Path) -> None:
    source = tmp_path / "legacy_manual.txt"
    source.write_bytes("RTX 5070 temperature limit\rGPU fan curve".encode("utf-8"))

    pages = extract_document(source)

    assert pages == [(None, "RTX 5070 temperature limit\nGPU fan curve")]


def test_rag_store_initializes_and_lists_empty_db(tmp_path: Path) -> None:
    store = RAGStore(db_path=tmp_path / "test.sqlite3")

    assert store.list_documents() == []
    assert store.search("RTX temperature") == []


def test_rag_store_delete_missing_document(tmp_path: Path) -> None:
    store = RAGStore(db_path=tmp_path / "test.sqlite3")

    assert store.delete_document(12345) is False


def test_ingest_search_duplicate_and_delete(tmp_path: Path) -> None:
    source = tmp_path / "gpu_manual.txt"
    source.write_text(
        "RTX graphics card thermal specification. " * 20,
        encoding="utf-8",
    )
    store = RAGStore(db_path=tmp_path / "rag.sqlite3")
    store._embed_texts = lambda texts, task="search_document", timeout=120.0: [  # type: ignore[method-assign]
        [1.0, 0.0] for _ in texts
    ]

    result = store.ingest_file(source)
    assert result.ok is True
    assert result.chunks >= 1

    documents = store.list_documents()
    assert len(documents) == 1
    assert documents[0]["source_name"] == "gpu_manual.txt"

    search_results = store.search("GPU temperature")
    assert search_results
    assert search_results[0]["source"] == "gpu_manual.txt"
    assert search_results[0]["score"] == 1.0

    duplicate = store.ingest_file(source)
    assert duplicate.skipped is True
    assert store.delete_document(documents[0]["id"]) is True
    assert store.list_documents() == []


def test_ollama_embedding_request_uses_nomic_task_prefix(tmp_path: Path, monkeypatch) -> None:
    import json
    from io import BytesIO

    import hardware_doctor.rag.store as rag_module

    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, exc_type, exc, tb):
            return False

        def read(self):
            return json.dumps({"embeddings": [[0.1, 0.2]]}).encode("utf-8")

    def fake_urlopen(request, timeout):
        captured["payload"] = json.loads(request.data.decode("utf-8"))
        captured["timeout"] = timeout
        return FakeResponse()

    monkeypatch.setattr(rag_module, "urlopen", fake_urlopen)
    store = RAGStore(db_path=tmp_path / "rag.sqlite3")

    result = store._embed_texts(["GPU temperature"], task="search_query")

    assert result == [[0.1, 0.2]]
    assert captured["payload"]["input"] == ["search_query: GPU temperature"]


def test_rag_search_uses_cross_language_lexical_fallback(tmp_path: Path) -> None:
    source = tmp_path / "rag_smoke_test.txt"
    source.write_text(
        "Unique verification phrase: BLUE-THERMAL-ORBIT-5070. "
        "Use this test document to verify retrieval and cite the source filename.",
        encoding="utf-8",
    )
    store = RAGStore(db_path=tmp_path / "rag.sqlite3")

    def fake_embeddings(texts, task="search_document", timeout=120.0):
        # Deliberately orthogonal vectors force the lexical fallback to do the work.
        vector = [1.0, 0.0] if task == "search_document" else [0.0, 1.0]
        return [vector for _ in texts]

    store._embed_texts = fake_embeddings  # type: ignore[method-assign]
    assert store.ingest_file(source).ok

    results = store.search("Какая уникальная контрольная фраза в тестовом документе? Укажи источник.")

    assert results
    assert results[0]["source"] == "rag_smoke_test.txt"
    assert "BLUE-THERMAL-ORBIT-5070" in results[0]["content"]
    assert results[0]["lexical_score"] >= 0.25
