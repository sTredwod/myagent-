"""Application paths for source runs and installed Windows builds."""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
import sys
from typing import Any


_REPORT_CATEGORIES = {
    "auto_doctor": "AutoDoctor",
    "diagnostics": "Diagnostics",
    "hardware_health": "HardwareHealth",
    "telemetry": "Telemetry",
}


def get_app_root() -> Path:
    """Return the writable data root for this application.

    Source runs keep data in the project directory. Frozen Windows installs
    store user data under LOCALAPPDATA so the application never writes into
    Program Files and user data survives application updates/uninstalls.
    """
    if getattr(sys, "frozen", False):
        import os

        local_app_data = os.environ.get("LOCALAPPDATA")
        if local_app_data:
            root = Path(local_app_data) / "HardwareDoctor"
        else:
            root = Path.home() / "AppData" / "Local" / "HardwareDoctor"
        root.mkdir(parents=True, exist_ok=True)
        return root
    return Path(__file__).resolve().parents[3]


def get_data_dir() -> Path:
    path = get_app_root() / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def get_database_path() -> Path:
    return get_data_dir() / "hardware_doctor.sqlite3"


def _report_datetime(value: Any = None) -> datetime:
    if isinstance(value, datetime):
        parsed = value
    elif isinstance(value, (int, float)):
        parsed = datetime.fromtimestamp(float(value)).astimezone()
    elif isinstance(value, str) and value.strip():
        try:
            parsed = datetime.fromisoformat(value.strip())
        except ValueError:
            parsed = datetime.now().astimezone()
    else:
        parsed = datetime.now().astimezone()

    # Keep an explicit report offset (for example +03:00) in the folder name.
    # Naive timestamps are interpreted in the machine's local timezone.
    return parsed.astimezone() if parsed.tzinfo is None else parsed


def create_report_directory(
    category: str,
    timestamp: Any = None,
    *,
    app_root: str | Path | None = None,
) -> Path:
    """Create a unique, timestamped directory under reports/<category>/.

    ``category`` is deliberately restricted to known report types so arbitrary
    user/model text can never become a filesystem path.
    """
    try:
        category_dir = _REPORT_CATEGORIES[category]
    except KeyError as exc:
        raise ValueError(f"Неизвестная категория отчёта: {category}") from exc

    root = Path(app_root) if app_root is not None else get_app_root()
    base = root / "reports" / category_dir
    base.mkdir(parents=True, exist_ok=True)

    stamp = _report_datetime(timestamp).strftime("%Y-%m-%d_%H-%M-%S")
    candidate = base / stamp
    suffix = 2
    while candidate.exists():
        candidate = base / f"{stamp}_{suffix:02d}"
        suffix += 1
    candidate.mkdir(parents=True, exist_ok=False)
    return candidate
