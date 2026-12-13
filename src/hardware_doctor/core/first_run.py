"""First-run setup helpers for Ollama and local AI models."""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from hardware_doctor.core.paths import get_app_root, get_data_dir

OLLAMA_BASE_URL = "http://127.0.0.1:11434"
CHAT_MODEL = "qwen3:8b"
EMBEDDING_MODEL = "nomic-embed-text"
REQUIRED_MODELS = (CHAT_MODEL, EMBEDDING_MODEL)

logger = logging.getLogger(__name__)


def normalize_model_name(name: str) -> str:
    value = str(name or "").strip().lower()
    return value if ":" in value else f"{value}:latest"


def extract_model_names(payload: dict[str, Any]) -> tuple[str, ...]:
    models = payload.get("models", []) if isinstance(payload, dict) else []
    return tuple(
        str(item.get("name", "")).strip()
        for item in models
        if isinstance(item, dict) and item.get("name")
    )


def model_is_installed(model: str, installed_models: tuple[str, ...] | list[str]) -> bool:
    target = normalize_model_name(model)
    return any(normalize_model_name(item) == target for item in installed_models)


def pull_progress_percent(payload: dict[str, Any]) -> int:
    if not isinstance(payload, dict):
        return 0
    if payload.get("status") == "success":
        return 100
    total = payload.get("total")
    completed = payload.get("completed")
    try:
        if total and completed is not None and float(total) > 0:
            return max(0, min(100, int(float(completed) * 100 / float(total))))
    except (TypeError, ValueError, ZeroDivisionError):
        return 0
    return 0


def first_run_marker_path(app_root: str | Path | None = None) -> Path:
    root = Path(app_root) if app_root is not None else get_app_root()
    return root / "data" / "first_run_completed.json"


def should_show_setup_wizard(
    app_root: str | Path | None = None,
    *,
    force: bool = False,
) -> bool:
    """Show onboarding on a fresh profile, or when explicitly requested."""
    if force:
        return True
    root = Path(app_root) if app_root is not None else get_app_root()
    marker = root / "data" / "first_run_completed.json"
    database = root / "data" / "hardware_doctor.sqlite3"
    return not marker.exists() and not database.exists()


def mark_setup_complete(
    *,
    ai_enabled: bool,
    app_root: str | Path | None = None,
) -> Path:
    data_dir = (Path(app_root) if app_root is not None else get_app_root()) / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    marker = data_dir / "first_run_completed.json"
    marker.write_text(
        json.dumps(
            {
                "completed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "ai_enabled": bool(ai_enabled),
                "chat_model": CHAT_MODEL if ai_enabled else None,
                "embedding_model": EMBEDDING_MODEL if ai_enabled else None,
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return marker


def find_ollama_executable() -> str | None:
    located = shutil.which("ollama.exe") or shutil.which("ollama")
    if located:
        return located

    local_app_data = os.environ.get("LOCALAPPDATA", "")
    program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
    program_files_x86 = os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")
    candidates = [
        str(Path(local_app_data) / "Programs" / "Ollama" / "ollama.exe") if local_app_data else "",
        str(Path(program_files) / "Ollama" / "ollama.exe"),
        str(Path(program_files_x86) / "Ollama" / "ollama.exe"),
    ]
    return next((candidate for candidate in candidates if candidate and Path(candidate).is_file()), None)


def get_ollama_models(timeout: float = 3.0, base_url: str = OLLAMA_BASE_URL) -> tuple[str, ...]:
    request = Request(f"{base_url.rstrip('/')}/api/tags", headers={"Accept": "application/json"})
    with urlopen(request, timeout=timeout) as response:
        payload = json.loads(response.read().decode("utf-8", errors="replace"))
    return extract_model_names(payload)


def ollama_is_ready(timeout: float = 1.5, base_url: str = OLLAMA_BASE_URL) -> bool:
    try:
        get_ollama_models(timeout=timeout, base_url=base_url)
        return True
    except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError):
        return False


def start_ollama_server(wait_seconds: float = 8.0) -> bool:
    """Start Ollama silently if installed, then wait briefly for its local API."""
    if ollama_is_ready():
        return True

    executable = find_ollama_executable()
    if not executable:
        return False

    try:
        creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.Popen(
            [executable, "serve"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=str(Path(executable).parent),
            creationflags=creation_flags,
            close_fds=True,
        )
    except OSError:
        logger.exception("Could not start Ollama server")
        return False

    deadline = time.monotonic() + max(0.0, wait_seconds)
    while time.monotonic() < deadline:
        if ollama_is_ready(timeout=1.0):
            return True
        time.sleep(0.25)
    return False


def probe_ollama() -> dict[str, Any]:
    """Detect Ollama, start its local server if possible, and list installed models."""
    executable = find_ollama_executable()
    connected = ollama_is_ready()
    started = False
    if not connected and executable:
        started = start_ollama_server(wait_seconds=12.0)
        connected = started or ollama_is_ready()
    models: tuple[str, ...] = ()
    if connected:
        try:
            models = get_ollama_models(timeout=4.0)
        except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError):
            connected = False
    return {
        "installed": bool(executable) or connected,
        "connected": connected,
        "executable": executable,
        "started": started,
        "models": models,
    }


def pull_ollama_model(
    model: str,
    *,
    progress_callback: Callable[[str, int, str], None] | None = None,
    base_url: str = OLLAMA_BASE_URL,
    timeout: float = 180.0,
) -> None:
    """Pull one model through Ollama's streaming HTTP API."""
    body = json.dumps({"name": model, "stream": True}).encode("utf-8")
    request = Request(
        f"{base_url.rstrip('/')}/api/pull",
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/x-ndjson"},
        method="POST",
    )
    saw_success = False
    try:
        with urlopen(request, timeout=timeout) as response:
            while True:
                raw_line = response.readline()
                if not raw_line:
                    break
                line = raw_line.decode("utf-8", errors="replace").strip()
                if not line:
                    continue
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if payload.get("error"):
                    raise RuntimeError(str(payload["error"]))
                status = str(payload.get("status", "Загрузка"))
                percent = pull_progress_percent(payload)
                if status == "success":
                    saw_success = True
                if progress_callback is not None:
                    progress_callback(model, percent, status)
    except HTTPError as exc:
        details = exc.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Ollama не смогла загрузить {model}: {details or exc}") from exc
    except (URLError, TimeoutError, OSError) as exc:
        raise RuntimeError(f"Ошибка загрузки {model}: {exc}") from exc

    if not saw_success:
        # Some Ollama versions end the stream without a final status event.
        installed = get_ollama_models(timeout=5.0, base_url=base_url)
        if not model_is_installed(model, installed):
            raise RuntimeError(f"Загрузка {model} завершилась без подтверждения установки.")

    if progress_callback is not None:
        progress_callback(model, 100, "Установлена")


def pull_required_models(
    *,
    progress_callback: Callable[[str, int, str], None] | None = None,
) -> tuple[str, ...]:
    """Download only missing models, one at a time."""
    installed = get_ollama_models(timeout=5.0)
    for model in REQUIRED_MODELS:
        if model_is_installed(model, installed):
            if progress_callback is not None:
                progress_callback(model, 100, "Уже установлена")
            continue
        pull_ollama_model(model, progress_callback=progress_callback)
        installed = get_ollama_models(timeout=5.0)
    return installed


def verify_ollama_components() -> dict[str, Any]:
    """Verify Qwen chat, Nomic embeddings, and the local RAG database."""
    installed = get_ollama_models(timeout=5.0)
    missing = [model for model in REQUIRED_MODELS if not model_is_installed(model, installed)]
    if missing:
        raise RuntimeError("Не установлены модели: " + ", ".join(missing))

    chat_body = json.dumps(
        {
            "model": CHAT_MODEL,
            "messages": [{"role": "user", "content": "Ответь одним словом: ГОТОВО."}],
            "stream": False,
            "options": {"num_predict": 32, "temperature": 0},
        }
    ).encode("utf-8")
    chat_request = Request(
        f"{OLLAMA_BASE_URL}/api/chat",
        data=chat_body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(chat_request, timeout=300.0) as response:
            chat_payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Проверка Qwen3 не прошла: {exc}") from exc

    chat_message = chat_payload.get("message", {}) if isinstance(chat_payload, dict) else {}
    chat_ok = bool(
        isinstance(chat_message, dict)
        and (str(chat_message.get("content", "")).strip() or str(chat_message.get("thinking", "")).strip())
    )
    if not chat_ok:
        raise RuntimeError("Qwen3 запущена, но не вернула ответ на проверочный запрос.")

    embed_body = json.dumps(
        {"model": EMBEDDING_MODEL, "input": "Hardware Doctor проверка базы знаний"}
    ).encode("utf-8")
    embed_request = Request(
        f"{OLLAMA_BASE_URL}/api/embed",
        data=embed_body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(embed_request, timeout=120.0) as response:
            embed_payload = json.loads(response.read().decode("utf-8", errors="replace"))
    except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"Проверка Nomic Embeddings не прошла: {exc}") from exc

    embeddings = embed_payload.get("embeddings", []) if isinstance(embed_payload, dict) else []
    embedding_ok = bool(
        isinstance(embeddings, list)
        and embeddings
        and isinstance(embeddings[0], list)
        and embeddings[0]
    )
    if not embedding_ok:
        raise RuntimeError("Nomic Embeddings не вернула вектор для проверки.")

    # Initialize the SQLite RAG schema in the user's data directory.
    from hardware_doctor.rag.store import RAGStore

    store = RAGStore()
    rag_ok = store.db_path.is_file()
    if not rag_ok:
        raise RuntimeError("Не удалось создать локальную базу знаний.")

    return {
        "chat_model": CHAT_MODEL,
        "chat_ok": chat_ok,
        "embedding_model": EMBEDDING_MODEL,
        "embedding_ok": embedding_ok,
        "rag_database": str(store.db_path),
        "rag_ok": rag_ok,
    }
