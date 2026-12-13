"""Discovery, comparison and trend helpers for saved Auto Doctor sessions."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable


SESSION_REPORT_NAME = "auto_doctor.json"

# (UI label, telemetry field, statistic, unit)
SESSION_METRICS: tuple[tuple[str, str, str, str], ...] = (
    ("Загрузка CPU — средняя", "cpu_usage_percent", "avg", "%"),
    ("Загрузка CPU — максимум", "cpu_usage_percent", "max", "%"),
    ("Температура CPU — средняя", "cpu_temperature_c", "avg", "°C"),
    ("Температура CPU — максимум", "cpu_temperature_c", "max", "°C"),
    ("Частота CPU — средняя", "cpu_frequency_mhz", "avg", "МГц"),
    ("RAM — среднее использование", "ram_usage_percent", "avg", "%"),
    ("RAM — максимум использования", "ram_usage_percent", "max", "%"),
    ("Загрузка GPU — средняя", "gpu_utilization_percent", "avg", "%"),
    ("Загрузка GPU — максимум", "gpu_utilization_percent", "max", "%"),
    ("Температура GPU — средняя", "gpu_temperature_c", "avg", "°C"),
    ("Температура GPU — максимум", "gpu_temperature_c", "max", "°C"),
    ("VRAM — среднее использование", "gpu_memory_percent", "avg", "%"),
    ("VRAM — максимум использования", "gpu_memory_percent", "max", "%"),
    ("Мощность GPU — средняя", "gpu_power_w", "avg", "Вт"),
    ("Частота ядра GPU — средняя", "gpu_core_clock_mhz", "avg", "МГц"),
    ("Частота памяти GPU — средняя", "gpu_memory_clock_mhz", "avg", "МГц"),
    ("Вентилятор GPU — среднее", "gpu_fan_percent", "avg", "%"),
)


def _parse_timestamp(value: Any, fallback: str = "") -> float | None:
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.strip()).astimezone().timestamp()
        except ValueError:
            pass
    if fallback:
        try:
            parsed = datetime.strptime(fallback, "%Y-%m-%d_%H-%M-%S").astimezone()
            return parsed.timestamp()
        except ValueError:
            pass
    return None


def load_auto_doctor_report(report_path: str | Path) -> dict[str, Any]:
    """Load and validate one Auto Doctor JSON report."""
    path = Path(report_path)
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, dict) or not isinstance(payload.get("analysis"), dict):
        raise ValueError(f"Некорректный отчёт Auto Doctor: {path}")
    if payload.get("report_type") not in (None, "auto_doctor_session"):
        raise ValueError(f"Файл не является отчётом Auto Doctor: {path}")
    return payload


def discover_auto_doctor_sessions(report_root: str | Path) -> list[dict[str, Any]]:
    """Read session summaries from reports/AutoDoctor/*/auto_doctor.json."""
    root = Path(report_root)
    if not root.exists():
        return []

    sessions: list[dict[str, Any]] = []
    for report_path in root.glob(f"*/{SESSION_REPORT_NAME}"):
        try:
            report = load_auto_doctor_report(report_path)
        except (OSError, UnicodeError, json.JSONDecodeError, ValueError) as exc:
            # Keep damaged/incomplete reports from breaking the whole history view.
            continue

        analysis = report.get("analysis") or {}
        created_at = str(report.get("report_created_at") or "")
        timestamp = _parse_timestamp(created_at, report_path.parent.name)
        if timestamp is None:
            timestamp = report_path.stat().st_mtime
        duration = analysis.get("duration_seconds")
        try:
            duration = max(0.0, float(duration or 0.0))
        except (TypeError, ValueError):
            duration = 0.0
        try:
            sample_count = int(analysis.get("samples") or len(report.get("samples") or []))
        except (TypeError, ValueError):
            sample_count = len(report.get("samples") or [])

        # Keep only the summary in the history index. Full sample arrays are
        # loaded on demand when a report is opened or sent to Qwen.
        summary_report = dict(report)
        summary_report.pop("samples", None)

        sessions.append({
            "directory": report_path.parent,
            "report_path": report_path,
            "markdown_path": report_path.parent / "auto_doctor.md",
            "qwen_markdown_path": report_path.parent / "qwen_analysis.md",
            "qwen_json_path": report_path.parent / "qwen_analysis.json",
            "report": summary_report,
            "created_at": created_at,
            "timestamp": timestamp,
            "sample_count": sample_count,
            "duration_seconds": duration,
            "status": str(analysis.get("status") or "unknown"),
        })

    return sorted(sessions, key=lambda item: item["timestamp"], reverse=True)


def _metric_value(report: dict[str, Any], field: str, statistic: str) -> float | None:
    analysis = report.get("analysis") if isinstance(report.get("analysis"), dict) else {}
    metrics = analysis.get("metrics") if isinstance(analysis.get("metrics"), dict) else {}
    entry = metrics.get(field) if isinstance(metrics.get(field), dict) else {}
    value = entry.get(statistic)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def compare_auto_doctor_reports(
    older: dict[str, Any], newer: dict[str, Any]
) -> list[dict[str, Any]]:
    """Return comparable summary rows; delta is newer minus older."""
    rows: list[dict[str, Any]] = [
        {
            "label": "Длительность сессии",
            "older": float((older.get("analysis") or {}).get("duration_seconds") or 0.0),
            "newer": float((newer.get("analysis") or {}).get("duration_seconds") or 0.0),
            "unit": "с",
        },
        {
            "label": "Количество измерений",
            "older": float((older.get("analysis") or {}).get("samples") or len(older.get("samples") or [])),
            "newer": float((newer.get("analysis") or {}).get("samples") or len(newer.get("samples") or [])),
            "unit": "шт.",
        },
    ]
    for label, field, statistic, unit in SESSION_METRICS:
        rows.append({
            "label": label,
            "older": _metric_value(older, field, statistic),
            "newer": _metric_value(newer, field, statistic),
            "unit": unit,
        })
    for row in rows:
        left, right = row["older"], row["newer"]
        row["delta"] = round(right - left, 1) if left is not None and right is not None else None
    return rows


def build_session_trend_samples(
    sessions: Iterable[dict[str, Any]],
    field: str,
    statistic: str = "avg",
) -> list[dict[str, Any]]:
    """Build chart points for a metric across sessions, ordered oldest to newest."""
    points: list[dict[str, Any]] = []
    for session in sessions:
        report = session.get("report") if isinstance(session.get("report"), dict) else {}
        timestamp = session.get("timestamp")
        if timestamp is None:
            timestamp = _parse_timestamp(
                session.get("created_at"),
                Path(session.get("directory", "")).name,
            )
        value = _metric_value(report, field, statistic)
        if timestamp is None or value is None:
            continue
        points.append({
            "timestamp": float(timestamp),
            "value": value,
            "session": str(session.get("directory", "")),
        })
    return sorted(points, key=lambda item: item["timestamp"])
