"""Export diagnostic snapshots as JSON and Markdown."""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from hardware_doctor.core.diagnostics import Finding, assess_hardware_health, overall_status
from hardware_doctor.core.system_info import SystemSnapshot
from hardware_doctor.core.windows_events import WindowsEvent


def build_report(
    snapshot: SystemSnapshot,
    findings: list[Finding],
    events: list[WindowsEvent] | None = None,
) -> dict[str, Any]:
    status, severity = overall_status(findings)
    return {
        "application": "Hardware Doctor",
        "report_created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "overall_status": status,
        "status_level": severity,
        "system": snapshot.to_dict(),
        "findings": [item.to_dict() for item in findings],
        "windows_events": [item.to_dict() for item in (events or [])],
    }


def save_json_report(report: dict[str, Any], directory: str | Path) -> Path:
    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    filename = "hardware_health.json" if report.get("report_type") == "extended_hardware_health" else "diagnostics.json"
    path = target_dir / filename
    path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    return path


def save_markdown_report(report: dict[str, Any], directory: str | Path) -> Path:
    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / "diagnostics.md"
    system = report["system"]
    gpu = system.get("gpu") or {}
    lines = [
        "# Hardware Doctor — отчёт диагностики",
        "",
        f"- Дата отчёта: {report['report_created_at']}",
        f"- Компьютер: {system['computer_name']}",
        f"- ОС: {system['operating_system']} {system['os_version']}",
        f"- Итог: **{report['overall_status']}**",
        "",
        "## Состояние системы",
        "",
        f"- Процессор: {system['cpu_name']}",
        f"- Загрузка CPU: {system['cpu_usage_percent']}%",
        f"- ОЗУ: {system['ram_used_gb']} / {system['ram_total_gb']} ГБ ({system['ram_usage_percent']}%)",
        f"- Диск: {system['disk_used_gb']} / {system['disk_total_gb']} ГБ ({system['disk_usage_percent']}%)",
    ]
    if gpu:
        lines.extend([
            f"- GPU: {gpu.get('name', 'Unknown')}",
            f"- Температура GPU: {gpu.get('temperature_c') if gpu.get('temperature_c') is not None else 'нет данных'} °C",
            f"- Загрузка GPU: {gpu.get('utilization_percent') if gpu.get('utilization_percent') is not None else 'нет данных'}%",
        ])
    lines.extend(["", "## Найденные признаки", ""])
    if not report["findings"]:
        lines.append("По результатам проверки замечаний не обнаружено.")
    for index, finding in enumerate(report["findings"], start=1):
        lines.extend([
            f"### {index}. [{finding['severity'].upper()}] {finding['title']}",
            f"**Наблюдение:** {finding['evidence']}",
            f"**Рекомендация:** {finding['recommendation']}",
            "",
        ])
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def build_hardware_health_export(health: dict[str, Any], findings: list[Finding]) -> dict[str, Any]:
    """Build a standalone export payload for extended hardware health evidence."""
    assessment = assess_hardware_health(health, findings)
    return {
        "application": "Hardware Doctor",
        "report_type": "extended_hardware_health",
        "report_created_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "collected_at": health.get("collected_at"),
        "overall_status": assessment["status"],
        "status_level": assessment["severity"],
        "assessment": assessment,
        "hardware_health": health,
        "findings": [item.to_dict() for item in findings],
    }


def save_hardware_health_markdown(report: dict[str, Any], directory: str | Path) -> Path:
    """Save a readable Markdown report for extended hardware health data."""
    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    path = target_dir / "hardware_health.md"
    health = report.get("hardware_health") or {}
    lines = [
        "# Hardware Doctor — расширенная диагностика",
        "",
        f"- Дата отчёта: {report.get('report_created_at', 'н/д')}",
        f"- Итог: **{report.get('overall_status', 'н/д')}**",
        "",
    ]
    assessment = report.get("assessment") or {}
    if assessment.get("missing_data"):
        lines.append("- Недоступные источники: " + ", ".join(assessment["missing_data"]))
    lines.extend(["", "## Температурные датчики", ""])
    sensors = (health.get("temperature_sensors") or {}).get("sensors", [])
    if sensors:
        lines.extend([f"- {item.get('name')}: {item.get('temperature_c')} °C" for item in sensors])
    else:
        lines.append("Температурные датчики CPU не предоставлены источником данных.")

    lines.extend(["", "## Видеокарта", ""])
    gpu = health.get("gpu") or {}
    if gpu:
        for key, label, suffix in (
            ("name", "Модель", ""), ("temperature_c", "Температура GPU", " °C"),
            ("memory_temperature_c", "Температура памяти GPU", " °C"),
            ("utilization_percent", "Загрузка GPU", "%"), ("memory_used_mb", "Использовано VRAM", " МБ"),
            ("memory_total_mb", "Всего VRAM", " МБ"), ("power_w", "Потребление GPU", " Вт"),
            ("power_limit_w", "Лимит мощности", " Вт"), ("fan_percent", "Вентилятор", "%"),
            ("core_clock_mhz", "Частота ядра", " МГц"), ("memory_clock_mhz", "Частота памяти", " МГц"),
            ("performance_state", "P-State", ""),
        ):
            if gpu.get(key) is not None:
                lines.append(f"- {label}: {gpu.get(key)}{suffix}")
    else:
        lines.append("NVIDIA SMI не предоставила телеметрию.")

    lines.extend(["", "## Накопители и SMART", ""])
    disks = (health.get("storage") or {}).get("disks", [])
    if disks:
        for disk in disks:
            lines.append(f"### {disk.get('name', 'Накопитель')}")
            for key, label, suffix in (
                ("health_status", "Состояние Windows", ""), ("operational_status", "Рабочее состояние", ""),
                ("temperature_c", "Температура", " °C"), ("wear_percent", "Износ", "%"),
                ("power_on_hours", "Часы работы", " ч"),
                ("read_errors_uncorrected", "Неисправленные ошибки чтения", ""),
                ("write_errors_uncorrected", "Неисправленные ошибки записи", ""),
            ):
                if disk.get(key) is not None:
                    lines.append(f"- {label}: {disk.get(key)}{suffix}")
            if not disk.get("reliability_counters_available"):
                lines.append("- SMART/reliability counters: недоступны")
            lines.append("")
    else:
        lines.append("Windows не предоставила список физических дисков.")

    crash = health.get("crash_diagnostics") or {}
    lines.extend(["", "## BSOD, WHEA и дампы", ""])
    lines.append(f"- События BugCheck: {len(crash.get('bugchecks', []))}")
    for item in crash.get("bugchecks", []):
        lines.append(f"  - {item.get('time_created')}: {item.get('bugcheck_code') or 'код не извлечён'}")
    lines.append(f"- События WHEA: {len(crash.get('whea_events', []))}")
    lines.append(f"- Файлы дампов: {len(crash.get('dump_files', []))}")
    for item in crash.get("dump_files", []):
        lines.append(f"  - {item.get('path')} ({item.get('size_mb')} МБ)")

    memory = health.get("memory") or {}
    lines.extend(["", "## Оперативная память", ""])
    for key, label, suffix in (
        ("physical_total_gb", "Физическая память", " ГБ"),
        ("physical_available_gb", "Доступно", " ГБ"),
        ("physical_used_percent", "Использование RAM", "%"),
        ("pagefile_total_gb", "Файл подкачки", " ГБ"),
        ("pagefile_used_percent", "Использование файла подкачки", "%"),
    ):
        if memory.get(key) is not None:
            lines.append(f"- {label}: {memory.get(key)}{suffix}")
    lines.extend(["", "## Найденные признаки", ""])
    if report.get("findings"):
        for index, item in enumerate(report["findings"], start=1):
            lines.extend([
                f"### {index}. [{str(item.get('severity', 'info')).upper()}] {item.get('title')}",
                f"- Наблюдение: {item.get('evidence')}",
                f"- Рекомендация: {item.get('recommendation')}",
                "",
            ])
    else:
        lines.append("По результатам проверки замечаний не обнаружено.")
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")
    return path


def save_ai_report_analysis(
    analysis_text: str,
    model: str,
    directory: str | Path,
    *,
    source_report: str = "auto_doctor.json",
) -> tuple[Path, Path]:
    """Save the local model's interpretation next to the source report."""
    target_dir = Path(directory)
    target_dir.mkdir(parents=True, exist_ok=True)
    markdown_path = target_dir / "qwen_analysis.md"
    json_path = target_dir / "qwen_analysis.json"
    payload = {
        "application": "Hardware Doctor",
        "analysis_type": "qwen_report_analysis",
        "model": model,
        "analyzed_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_report": source_report,
        "analysis": analysis_text,
    }
    markdown_path.write_text(analysis_text.strip() + "\n", encoding="utf-8")
    json_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    return json_path, markdown_path
