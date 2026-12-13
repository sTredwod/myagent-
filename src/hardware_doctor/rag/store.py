"""Local document ingestion and vector retrieval using Ollama embeddings + SQLite."""
from __future__ import annotations

import hashlib
from contextlib import contextmanager
import json
import math
import re
import sqlite3
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from hardware_doctor.core.paths import get_database_path

DEFAULT_OLLAMA_URL = "http://127.0.0.1:11434"
DEFAULT_EMBEDDING_MODEL = "nomic-embed-text"
SUPPORTED_EXTENSIONS = {".pdf", ".docx", ".txt", ".md", ".log", ".csv", ".json"}
MAX_FILE_SIZE_BYTES = 30 * 1024 * 1024
CHUNK_SIZE = 1100
CHUNK_OVERLAP = 160
TOKEN_PATTERN = re.compile(r"[a-z0-9]+|[а-яё]+", re.IGNORECASE)
RAG_STOPWORDS = {
    "а", "без", "бы", "в", "во", "вот", "вы", "где", "для", "до", "его", "ее", "если",
    "же", "за", "и", "из", "или", "имя", "как", "какая", "какой", "какие", "к", "мне",
    "мы", "на", "над", "не", "но", "о", "об", "от", "по", "под", "при", "про", "с",
    "со", "так", "то", "у", "что", "это", "этот", "эта", "the", "a", "an", "and",
    "or", "of", "to", "in", "on", "is", "are", "for", "with", "this", "that",
}
# Nomic Embed Text is primarily English-oriented. Expand common Russian hardware/document
# terms so short Russian questions can still find English-language datasheets and notes.
RAG_TERM_EXPANSIONS = {
    "тест": "test", "документ": "document", "уник": "unique", "фраз": "phrase",
    "контроль": "verification", "источник": "source", "руковод": "manual",
    "даташит": "datasheet", "инструкц": "instruction", "температур": "temperature",
    "видеокарт": "gpu", "графическ": "gpu", "процессор": "cpu", "памят": "memory",
    "накопител": "drive", "диск": "disk", "ошибк": "error", "сбо": "failure",
}


def _search_terms(text: str) -> set[str]:
    terms = {token.lower() for token in TOKEN_PATTERN.findall(text)}
    terms = {token for token in terms if token not in RAG_STOPWORDS and len(token) > 1}
    expanded = set(terms)
    for token in terms:
        for stem, english_term in RAG_TERM_EXPANSIONS.items():
            if token.startswith(stem):
                expanded.add(english_term)
    return expanded


def lexical_similarity(query: str, content: str) -> float:
    query_terms = _search_terms(query)
    if not query_terms:
        return 0.0
    content_terms = _search_terms(content)
    return len(query_terms & content_terms) / len(query_terms)


@dataclass(frozen=True)
class IngestResult:
    ok: bool
    name: str
    chunks: int = 0
    skipped: bool = False
    message: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def chunk_text(text: str, chunk_size: int = CHUNK_SIZE, overlap: int = CHUNK_OVERLAP) -> list[str]:
    """Split text into overlapping, readable chunks without dropping content."""
    normalized = "\n".join(line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").splitlines())
    normalized = "\n".join(part for part in normalized.split("\n") if part.strip()).strip()
    if not normalized:
        return []
    if chunk_size < 200 or overlap < 0 or overlap >= chunk_size:
        raise ValueError("Invalid chunk size/overlap configuration.")

    chunks: list[str] = []
    start = 0
    length = len(normalized)
    while start < length:
        end = min(start + chunk_size, length)
        if end < length:
            # Prefer ending at a paragraph or sentence boundary when practical.
            boundary = max(
                normalized.rfind("\n", start + chunk_size // 2, end),
                normalized.rfind(". ", start + chunk_size // 2, end),
            )
            if boundary > start:
                end = boundary + (1 if normalized[boundary] == "." else 0)
        piece = normalized[start:end].strip()
        if piece:
            chunks.append(piece)
        if end >= length:
            break
        start = max(start + 1, end - overlap)
    return chunks


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    dot = sum(a * b for a, b in zip(left, right))
    left_norm = math.sqrt(sum(value * value for value in left))
    right_norm = math.sqrt(sum(value * value for value in right))
    if left_norm == 0 or right_norm == 0:
        return 0.0
    return dot / (left_norm * right_norm)


def extract_document(path: str | Path) -> list[tuple[int | None, str]]:
    """Return (page, text) pairs. Page is populated for PDFs."""
    source = Path(path)
    suffix = source.suffix.lower()
    if suffix not in SUPPORTED_EXTENSIONS:
        raise ValueError(f"Формат {suffix or '(без расширения)'} не поддерживается.")
    if not source.is_file():
        raise FileNotFoundError(f"Файл не найден: {source}")
    if source.stat().st_size > MAX_FILE_SIZE_BYTES:
        raise ValueError("Файл больше 30 МБ. Разделите его на несколько документов.")

    if suffix == ".pdf":
        try:
            from pypdf import PdfReader
        except ImportError as exc:
            raise RuntimeError("Для чтения PDF выполните .\\setup.ps1 (пакет pypdf).") from exc
        reader = PdfReader(str(source))
        pages = [(index + 1, (page.extract_text() or "").strip()) for index, page in enumerate(reader.pages)]
        return [(page, text) for page, text in pages if text]

    if suffix == ".docx":
        try:
            from docx import Document
        except ImportError as exc:
            raise RuntimeError("Для чтения DOCX выполните .\\setup.ps1 (пакет python-docx).") from exc
        document = Document(str(source))
        parts = [paragraph.text.strip() for paragraph in document.paragraphs if paragraph.text.strip()]
        for table in document.tables:
            for row in table.rows:
                cells = [cell.text.strip().replace("\n", " / ") for cell in row.cells]
                if any(cells):
                    parts.append(" | ".join(cells))
        return [(None, "\n".join(parts))] if parts else []

    raw = source.read_bytes()
    text = ""
    for encoding in ("utf-8-sig", "cp1251", "utf-16", "latin-1"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    # Normalize line endings so extracted text is identical on Windows and Unix.
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    return [(None, text.strip())] if text.strip() else []


class RAGStore:
    """SQLite-backed vector index; embeddings are generated locally by Ollama."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        base_url: str = DEFAULT_OLLAMA_URL,
        embedding_model: str = DEFAULT_EMBEDDING_MODEL,
    ) -> None:
        self.db_path = Path(db_path) if db_path else get_database_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.base_url = base_url.rstrip("/")
        self.embedding_model = embedding_model
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        connection = self._connect()
        try:
            yield connection
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            connection.close()

    def _initialize(self) -> None:
        with self._connection() as connection:
            connection.execute("PRAGMA journal_mode=WAL")
            connection.execute(
                """CREATE TABLE IF NOT EXISTS documents (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_name TEXT NOT NULL,
                    source_path TEXT NOT NULL,
                    content_hash TEXT NOT NULL,
                    added_at TEXT NOT NULL,
                    UNIQUE(content_hash)
                )"""
            )
            connection.execute(
                """CREATE TABLE IF NOT EXISTS document_chunks (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
                    chunk_index INTEGER NOT NULL,
                    page INTEGER,
                    content TEXT NOT NULL,
                    embedding TEXT NOT NULL
                )"""
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_document_chunks_document ON document_chunks(document_id)"
            )

    def _embed_texts(
        self,
        texts: list[str],
        task: str = "search_document",
        timeout: float = 120.0,
    ) -> list[list[float]]:
        if not texts:
            return []
        # Nomic Embed Text uses task prefixes to distinguish indexed passages from search queries.
        prefix = "search_query: " if task == "search_query" else "search_document: "
        prepared_texts = [text if text.startswith(prefix) else prefix + text for text in texts]
        request_data = json.dumps(
            {"model": self.embedding_model, "input": prepared_texts, "keep_alive": "10m"},
            ensure_ascii=False,
        ).encode("utf-8")
        request = Request(
            f"{self.base_url}/api/embed",
            data=request_data,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8", errors="replace"))
        except HTTPError as exc:
            detail = exc.read().decode("utf-8", errors="replace")[:500]
            if exc.code == 404 or "not found" in detail.lower():
                raise RuntimeError(
                    f"Модель эмбеддингов {self.embedding_model} не найдена. "
                    f"В PowerShell выполните: ollama pull {self.embedding_model}"
                ) from exc
            raise RuntimeError(f"Ollama embeddings вернула HTTP {exc.code}: {detail}") from exc
        except (URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            raise RuntimeError(f"Не удалось получить embeddings от Ollama: {exc}") from exc

        embeddings = payload.get("embeddings")
        if not isinstance(embeddings, list) or len(embeddings) != len(texts):
            raise RuntimeError("Ollama вернула некорректный ответ embeddings.")
        normalized: list[list[float]] = []
        for embedding in embeddings:
            if not isinstance(embedding, list) or not embedding:
                raise RuntimeError("Ollama вернула пустой embedding.")
            normalized.append([float(value) for value in embedding])
        return normalized

    def ingest_file(self, file_path: str | Path) -> IngestResult:
        source = Path(file_path).expanduser().resolve()
        if source.stat().st_size > MAX_FILE_SIZE_BYTES:
            raise ValueError("Файл больше 30 МБ. Разделите его на несколько документов.")
        raw = source.read_bytes()
        content_hash = hashlib.sha256(raw).hexdigest()
        with self._connection() as connection:
            duplicate = connection.execute(
                "SELECT id FROM documents WHERE content_hash = ?", (content_hash,)
            ).fetchone()
        if duplicate:
            return IngestResult(True, source.name, 0, True, "Документ уже находится в базе знаний.")

        pages = extract_document(source)
        all_chunks: list[tuple[int | None, str]] = []
        for page_number, text in pages:
            all_chunks.extend((page_number, part) for part in chunk_text(text))
        if not all_chunks:
            raise ValueError("В документе не найден извлекаемый текст. Возможно, PDF содержит только сканы.")

        embeddings: list[list[float]] = []
        texts = [chunk for _, chunk in all_chunks]
        for offset in range(0, len(texts), 16):
            embeddings.extend(self._embed_texts(texts[offset:offset + 16]))

        with self._connection() as connection:
            # Replacing a file at the same path removes its stale indexed version.
            old = connection.execute(
                "SELECT id FROM documents WHERE source_path = ?", (str(source),)
            ).fetchone()
            if old:
                connection.execute("DELETE FROM documents WHERE id = ?", (old["id"],))
            cursor = connection.execute(
                """INSERT INTO documents(source_name, source_path, content_hash, added_at)
                   VALUES (?, ?, ?, ?)""",
                (source.name, str(source), content_hash, datetime.now().astimezone().isoformat(timespec="seconds")),
            )
            document_id = int(cursor.lastrowid)
            connection.executemany(
                """INSERT INTO document_chunks(document_id, chunk_index, page, content, embedding)
                   VALUES (?, ?, ?, ?, ?)""",
                [
                    (document_id, index, page, content, json.dumps(vector, separators=(",", ":")))
                    for index, ((page, content), vector) in enumerate(zip(all_chunks, embeddings), start=1)
                ],
            )
        return IngestResult(True, source.name, len(all_chunks), False, "Документ добавлен в базу знаний.")

    def ingest_files(self, file_paths: list[str] | tuple[str, ...]) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        for file_path in file_paths:
            name = Path(file_path).name
            try:
                results.append(self.ingest_file(file_path).to_dict())
            except Exception as exc:
                results.append(
                    IngestResult(False, name, 0, False, f"{type(exc).__name__}: {exc}").to_dict()
                )
        return results

    def list_documents(self) -> list[dict[str, Any]]:
        with self._connection() as connection:
            rows = connection.execute(
                """SELECT d.id, d.source_name, d.source_path, d.added_at, COUNT(c.id) AS chunks
                   FROM documents d LEFT JOIN document_chunks c ON c.document_id = d.id
                   GROUP BY d.id ORDER BY d.added_at DESC"""
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_document(self, document_id: int) -> bool:
        with self._connection() as connection:
            cursor = connection.execute("DELETE FROM documents WHERE id = ?", (int(document_id),))
            return cursor.rowcount > 0

    def search(self, query: str, top_k: int = 4) -> list[dict[str, Any]]:
        query = query.strip()
        if not query:
            return []
        with self._connection() as connection:
            rows = connection.execute(
                """SELECT d.source_name, c.page, c.chunk_index, c.content, c.embedding
                   FROM document_chunks c JOIN documents d ON d.id = c.document_id"""
            ).fetchall()
        if not rows:
            return []

        query_embedding = self._embed_texts([query], task="search_query")[0]
        ranked: list[dict[str, Any]] = []
        for row in rows:
            try:
                vector = json.loads(row["embedding"])
                semantic_score = cosine_similarity(query_embedding, vector)
            except (TypeError, ValueError, json.JSONDecodeError):
                semantic_score = 0.0
            lexical_score = lexical_similarity(query, row["content"])
            # Lexical matching is especially useful for exact IDs, model names and
            # Russian queries against English-language documentation.
            score = max(semantic_score, lexical_score * 0.85)
            ranked.append(
                {
                    "source": row["source_name"],
                    "page": row["page"],
                    "chunk": row["chunk_index"],
                    "score": round(score, 4),
                    "semantic_score": round(semantic_score, 4),
                    "lexical_score": round(lexical_score, 4),
                    "content": row["content"],
                }
            )
        ranked.sort(key=lambda item: item["score"], reverse=True)
        # Require either meaningful vector similarity or at least a modest lexical match.
        relevant = [
            item for item in ranked
            if item["semantic_score"] >= 0.20 or item["lexical_score"] >= 0.25
        ]
        return relevant[:max(1, min(int(top_k), 8))]
