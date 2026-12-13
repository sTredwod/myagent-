"""Transparent rule-based checks; findings are hypotheses, not diagnoses."""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

from hardware_doctor.core.system_info import SystemSnapshot
from hardware_doctor.core.windows_events import WindowsEvent


@dataclass
class Finding:
    severity: str
    title: str
    evidence: str
    recommendation: str
    category: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def analyze_snapshot(
    snapshot: SystemSnapshot,
    events: list[WindowsEvent] | None = None,
) -> list[Finding]:
    findings: list[Finding] = []

    if snapshot.cpu_usage_percent >= 95:
        findings.append(Finding(
            "warning", "Высокая загрузка процессора",
            f"Текущая загрузка CPU: {snapshot.cpu_usage_percent:.1f}%.",
            "Посмотрите процессы с высокой нагрузкой и повторите замер после закрытия фоновых задач.",
            "performance",
        ))
    if snapshot.ram_usage_percent >= 90:
        findings.append(Finding(
            "warning", "Почти исчерпана оперативная память",
            f"Используется {snapshot.ram_used_gb:.2f} из {snapshot.ram_total_gb:.2f} ГБ ({snapshot.ram_usage_percent:.1f}%).",
            "Проверьте потребление памяти приложениями и наличие утечек памяти.",
            "memory",
        ))
    if snapshot.disk_usage_percent >= 90:
        findings.append(Finding(
            "warning", "Мало свободного места на системном диске",
            f"Занято {snapshot.disk_usage_percent:.1f}% диска.",
            "Проверьте крупные файлы и временные данные перед удалением.",
            "storage",
        ))

    gpu = snapshot.gpu
    if gpu and gpu.temperature_c is not None:
        if gpu.temperature_c >= 90:
            findings.append(Finding(
                "critical", "Высокая температура видеокарты",
                f"GPU: {gpu.name}; температура: {gpu.temperature_c:.0f} °C.",
                "Снизьте нагрузку и проверьте охлаждение, вентиляторы и чистоту радиатора. Сверьте температуру с пределами производителя.",
                "thermal",
            ))
        elif gpu.temperature_c >= 83:
            findings.append(Finding(
                "warning", "Повышенная температура видеокарты",
                f"GPU: {gpu.name}; температура: {gpu.temperature_c:.0f} °C.",
                "Проверьте температуру под длительной нагрузкой и сравните её с целевыми значениями производителя.",
                "thermal",
            ))

    event_list = events or []
    for event in event_list:
        provider = event.provider.lower()
        if event.event_id == 41 and "kernel-power" in provider:
            findings.append(Finding(
                "warning", "Зафиксировано неожиданное выключение Windows",
                "Kernel-Power, событие 41. Это подтверждает некорректное завершение работы, но само по себе не указывает на первопричину.",
                "Сопоставьте время события с BugCheck 1001, WHEA-Logger, температурой и журналами приложений.",
                "stability",
            ))
        elif event.event_id == 6008 and "eventlog" in provider:
            findings.append(Finding(
                "warning", "Windows зарегистрировала неожиданное завершение работы",
                "EventLog, событие 6008.",
                "Проверьте события непосредственно перед указанным временем; событие 6008 не определяет причину сбоя.",
                "stability",
            ))
        elif event.event_id == 1001 and ("bugcheck" in provider or "wer-systemerror" in provider):
            findings.append(Finding(
                "critical", "В журнале найдено событие BugCheck",
                event.message[:700] or "Windows зарегистрировала BugCheck 1001.",
                "Сохраните код остановки и проверьте дамп памяти в C:\\Windows\\Minidump.",
                "bsod",
            ))
        elif event.event_id == 4101 and "display" in provider:
            findings.append(Finding(
                "warning", "Видеодрайвер переставал отвечать",
                event.message[:500] or "Display, событие 4101.",
                "Проверьте стабильность драйвера GPU, температуры, питание и повторяемость сбоя.",
                "gpu_driver",
            ))
        elif event.event_id in {17, 18, 19, 20} and "whea-logger" in provider:
            severity = "critical" if event.event_id == 18 else "warning"
            findings.append(Finding(
                severity, "Обнаружено аппаратное событие WHEA",
                f"WHEA-Logger, событие {event.event_id}. {event.message[:500]}",
                "Сохраните полное описание события и проверьте, какой компонент указан в данных ошибки. Не делайте вывод о неисправной детали только по номеру события.",
                "hardware_error",
            ))

    # Avoid flooding the report if Windows has repeated the same event many times.
    unique: dict[tuple[str, str, str], Finding] = {}
    for finding in findings:
        key = (finding.category, finding.title, finding.evidence[:100])
        unique.setdefault(key, finding)
    return list(unique.values())


def overall_status(findings: list[Finding]) -> tuple[str, str]:
    if any(item.severity == "critical" for item in findings):
        return "Требует внимания", "critical"
    if findings:
        return "Есть замечания", "warning"
    return "Критичных признаков не найдено", "good"


def analyze_hardware_health(report: dict[str, Any]) -> list[Finding]:
    """Turn extended read-only hardware evidence into cautious, traceable findings."""
    findings: list[Finding] = []

    sensor_data = report.get("temperature_sensors") or {}
    for sensor in sensor_data.get("sensors", []):
        name = str(sensor.get("name") or "Temperature sensor")
        identifier = str(sensor.get("identifier") or "")
        value = sensor.get("temperature_c")
        if value is None:
            continue
        if not any(token in (name + " " + identifier).casefold() for token in ("cpu", "package", "tctl", "tdie")):
            continue
        if float(value) >= 95:
            findings.append(Finding(
                "warning", "Высокая температура датчика процессора",
                f"{name}: {float(value):.1f} °C (источник: {sensor_data.get('source') or 'внешний датчик'}).",
                "Повторите измерение под нагрузкой и в простое, проверьте охлаждение и сравните результат с температурным пределом конкретной модели CPU.",
                "thermal_cpu",
            ))

    storage = report.get("storage") or {}
    for disk in storage.get("disks", []):
        name = str(disk.get("name") or "Накопитель")
        status = str(disk.get("health_status") or "Unknown").casefold()
        operational = str(disk.get("operational_status") or "").casefold()
        wear = disk.get("wear_percent")
        read_errors = disk.get("read_errors_uncorrected")
        write_errors = disk.get("write_errors_uncorrected")

        if status in {"unhealthy", "warning"} or any(token in operational for token in ("lost communication", "failed", "degraded")):
            severity = "critical" if status == "unhealthy" or "failed" in operational else "warning"
            findings.append(Finding(
                severity, "Windows сообщает о проблемном состоянии накопителя",
                f"{name}: HealthStatus={disk.get('health_status')}; OperationalStatus={disk.get('operational_status')}.",
                "Сделайте резервную копию важных данных. Проверьте накопитель утилитой производителя и повторно считайте SMART; не запускайте исправление файловой системы до сохранения важных данных.",
                "storage_health",
            ))

        if wear is not None and float(wear) >= 90:
            findings.append(Finding(
                "critical" if float(wear) >= 98 else "warning",
                "Высокий показатель износа накопителя",
                f"{name}: Windows Storage Reliability Counter сообщает Wear={float(wear):.0f}%.",
                "Сверьте значение с документацией производителя и заранее проверьте резервную копию. Счётчик доступен не для всех контроллеров.",
                "storage_wear",
            ))

        if any(value is not None and float(value) > 0 for value in (read_errors, write_errors)):
            findings.append(Finding(
                "warning", "Накопитель сообщает о неисправленных ошибках чтения/записи",
                f"{name}: неисправленные ошибки чтения={read_errors}; записи={write_errors}.",
                "Сохраните резервную копию, проверьте SMART через фирменную утилиту и наблюдайте за изменением счётчиков.",
                "storage_errors",
            ))

    crash = report.get("crash_diagnostics") or {}
    for item in crash.get("bugchecks", []):
        code = item.get("bugcheck_code") or "код не извлечён"
        findings.append(Finding(
            "critical", "В истории Windows найден BSOD (BugCheck 1001)",
            f"{item.get('time_created', 'Время неизвестно')}; код остановки: {code}; источник: {item.get('provider', 'Unknown')}.",
            "Сохраните соответствующий дамп памяти и проанализируйте его WinDbg. Один код остановки с параметрами и стеком вызовов важнее предположений по общему описанию события.",
            "bsod",
        ))

    for item in crash.get("whea_events", []):
        event_id = int(item.get("event_id") or 0)
        findings.append(Finding(
            "critical" if event_id == 18 else "warning",
            f"Аппаратное событие WHEA-Logger {event_id}",
            f"{item.get('time_created', 'Время неизвестно')}: {str(item.get('message') or '')[:500]}",
            "Изучите полные данные события WHEA и повторяемость. Не объявляйте CPU, RAM или PCIe-устройство неисправным только по номеру события.",
            "whea",
        ))

    unique: dict[tuple[str, str, str], Finding] = {}
    for finding in findings:
        unique.setdefault((finding.category, finding.title, finding.evidence[:120]), finding)
    return list(unique.values())


def assess_hardware_health(report: dict[str, Any], findings: list[Finding] | None = None) -> dict[str, Any]:
    """Describe findings and missing telemetry separately to avoid false healthy claims."""
    current_findings = findings if findings is not None else analyze_hardware_health(report)
    missing: list[str] = []
    sensors = report.get("temperature_sensors") or {}
    if not sensors.get("cpu_sensors_available"):
        missing.append("температурные датчики CPU")
    storage = report.get("storage") or {}
    storage_disks = storage.get("disks", [])
    if not storage.get("available"):
        missing.append("список физических накопителей")
    elif storage_disks and not any(item.get("reliability_counters_available") for item in storage_disks):
        missing.append("SMART/Storage Reliability counters накопителей")
    if not (report.get("crash_diagnostics") or {}).get("available"):
        missing.append("журналы BSOD/WHEA")
    gpu = report.get("gpu") or {}
    if not gpu:
        missing.append("телеметрия NVIDIA")
    elif gpu.get("temperature_c") is None:
        missing.append("температура GPU")

    if current_findings:
        status, severity = overall_status(current_findings)
    elif missing:
        status, severity = "Признаков не найдено, но проверка неполная", "unknown"
    else:
        status, severity = "По доступным данным признаков не найдено", "good"
    return {"status": status, "severity": severity, "missing_data": missing}
