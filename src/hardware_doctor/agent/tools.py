"""Read-only diagnostic tools exposed to the local ReAct agent."""
from __future__ import annotations

import json
import platform
import sys
from pathlib import Path
from typing import Any

from hardware_doctor.core.diagnostics import analyze_snapshot, analyze_hardware_health, assess_hardware_health, overall_status
from hardware_doctor.core.hardware_health import collect_hardware_health_report
from hardware_doctor.core.system_info import collect_system_snapshot
from hardware_doctor.core.telemetry import TelemetryStore
from hardware_doctor.core.auto_doctor import analyze_telemetry
from hardware_doctor.core.windows_events import get_recent_windows_errors


def _dump(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, indent=2, default=str)


def get_system_overview() -> str:
    """Collect current CPU, RAM, system disk and available NVIDIA GPU metrics."""
    snapshot = collect_system_snapshot()
    return _dump(snapshot.to_dict())


def read_windows_system_events() -> str:
    """Read recent critical and error events from the Windows System log (last 7 days)."""
    if platform.system() != "Windows":
        return "Журнал Windows доступен только при запуске Hardware Doctor в Windows."
    events = get_recent_windows_errors()
    return _dump({
        "period": "последние 7 дней",
        "count": len(events),
        "events": [event.to_dict() for event in events[:25]],
        "note": "События журнала показывают факты регистрации, но не всегда устанавливают первопричину сбоя.",
    })


def get_hardware_health_report() -> str:
    """Read extended hardware health: CPU temperature sensors, NVIDIA telemetry, disk reliability, RAM pressure, BSOD and WHEA history."""
    report = collect_hardware_health_report()
    findings = analyze_hardware_health(report)
    report["findings"] = [finding.to_dict() for finding in findings]
    report["assessment"] = assess_hardware_health(report, findings)
    return _dump(report)


def run_full_diagnostics() -> str:
    """Run the built-in read-only diagnostics on live system metrics and Windows events."""
    snapshot = collect_system_snapshot()
    events = get_recent_windows_errors()
    findings = analyze_snapshot(snapshot, events)
    status, severity = overall_status(findings)
    return _dump({
        "status": status,
        "severity": severity,
        "snapshot": snapshot.to_dict(),
        "findings": [finding.to_dict() for finding in findings],
        "windows_events_count": len(events),
        "windows_events": [event.to_dict() for event in events[:15]],
    })



def get_telemetry_history(period_minutes: int = 60) -> str:
    """Summarize locally recorded CPU, RAM and NVIDIA GPU telemetry for the last N minutes (5-1440)."""
    minutes = max(5, min(int(period_minutes), 1440))
    store = TelemetryStore()
    summary = store.summarize(seconds=minutes * 60)
    if summary.get("samples", 0) == 0:
        return (
            "История телеметрии за выбранный период пуста. Открой раздел «Мониторинг» "
            "и запусти автомониторинг; после нескольких измерений агент сможет сравнить тренды."
        )
    summary["period"] = f"последние {minutes} минут"
    return _dump(summary)


def get_auto_diagnostic_report(period_minutes: int = 60) -> str:
    """Analyze recorded CPU/GPU/RAM telemetry for sustained thermal, memory-pressure and possible clock-limitation indicators."""
    minutes = max(1, min(int(period_minutes), 1440))
    store = TelemetryStore()
    samples = store.load_since(seconds=minutes * 60, limit=50000)
    report = analyze_telemetry(samples)
    report["period"] = f"последние {minutes} минут"
    return _dump(report)

def _resource_root() -> Path:
    if getattr(sys, "frozen", False):
        bundle_root = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        return bundle_root / "resources"
    # tools.py -> agent -> hardware_doctor -> src -> project root
    return Path(__file__).resolve().parents[3] / "resources"


def read_diagnostic_skill(skill_name: str) -> str:
    """Load a built-in diagnostic procedure: bsod, thermal, unexpected_shutdowns, storage, memory, or auto."""
    allowed = {
        "bsod": "bsod_analysis.md",
        "thermal": "thermal_diagnostics.md",
        "unexpected_shutdowns": "unexpected_shutdowns.md",
        "storage": "storage_health.md",
        "memory": "memory_diagnostics.md",
        "auto": "auto_doctor.md",
    }
    key = skill_name.strip().lower()
    filename = allowed.get(key)
    if not filename:
        return "Неизвестная инструкция. Доступны: bsod, thermal, unexpected_shutdowns, storage, memory, auto."

    path = _resource_root() / "skills" / filename
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        return f"Не удалось прочитать диагностическую инструкцию: {exc}"


def read_hardware_basics() -> str:
    """Read the local hardware knowledge note with basic diagnostic principles."""
    path = _resource_root() / "knowledge" / "hardware_basics.md"
    try:
        return path.read_text(encoding="utf-8")
    except OSError as exc:
        return f"Не удалось прочитать базу знаний: {exc}"


def build_diagnostic_tools(rag_store: Any | None = None) -> list[Any]:
    """Return read-only system tools and an optional local RAG search tool."""
    tools: list[Any] = [
        get_system_overview,
        read_windows_system_events,
        run_full_diagnostics,
        read_diagnostic_skill,
        read_hardware_basics,
        get_hardware_health_report,
        get_telemetry_history,
        get_auto_diagnostic_report,
    ]

    if rag_store is not None:
        def search_hardware_knowledge(query: str) -> str:
            """Search locally imported hardware manuals, datasheets and troubleshooting documents."""
            try:
                results = rag_store.search(query, top_k=4)
            except Exception as exc:
                return f"Ошибка поиска в локальной базе знаний: {type(exc).__name__}: {exc}"
            if not results:
                return (
                    "В локальной базе знаний пока нет подходящих фрагментов. "
                    "Не утверждай, что информация найдена в документах."
                )
            excerpts = []
            for index, item in enumerate(results, start=1):
                page = f", стр. {item['page']}" if item.get("page") else ""
                excerpts.append(
                    f"[{index}] Источник: {item['source']}{page}; "
                    f"релевантность: {item['score']:.3f}; фрагмент {item['chunk']}\n"
                    f"{item['content']}"
                )
            return "Найденные фрагменты локальной базы знаний (используй только как подтверждение того, что в них написано):\n\n" + "\n\n".join(excerpts)

        tools.append(search_hardware_knowledge)
    return tools
