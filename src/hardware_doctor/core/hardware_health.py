"""Extended, read-only hardware health collection for Windows PCs."""
from __future__ import annotations

import json
import os
import platform
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil

from hardware_doctor.core.system_info import get_gpu_info


CPU_SENSOR_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$namespaces = @('root/LibreHardwareMonitor', 'root/OpenHardwareMonitor')
$found = @()
$source = $null
foreach ($ns in $namespaces) {
    $items = @(Get-CimInstance -Namespace $ns -ClassName Sensor -ErrorAction SilentlyContinue |
        Where-Object { ([string]$_.SensorType) -eq 'Temperature' } |
        Select-Object Name, Identifier, SensorType, Value)
    if ($items.Count -gt 0) { $found = $items; $source = $ns; break }
}
[pscustomobject]@{ available = ($found.Count -gt 0); source = $source; sensors = @($found) } |
    ConvertTo-Json -Depth 4 -Compress
"""

STORAGE_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$rows = @()
$disks = @(Get-PhysicalDisk -ErrorAction SilentlyContinue)
foreach ($disk in $disks) {
    $counter = Get-StorageReliabilityCounter -PhysicalDisk $disk -ErrorAction SilentlyContinue
    $rows += [pscustomobject]@{
        FriendlyName = [string]$disk.FriendlyName
        Model = [string]$disk.Model
        SerialNumber = [string]$disk.SerialNumber
        MediaType = [string]$disk.MediaType
        BusType = [string]$disk.BusType
        HealthStatus = [string]$disk.HealthStatus
        OperationalStatus = (@($disk.OperationalStatus) -join ', ')
        SizeBytes = [int64]$disk.Size
        TemperatureC = if ($null -ne $counter) { $counter.Temperature } else { $null }
        WearPercent = if ($null -ne $counter) { $counter.Wear } else { $null }
        PowerOnHours = if ($null -ne $counter) { $counter.PowerOnHours } else { $null }
        ReadErrorsUncorrected = if ($null -ne $counter) { $counter.ReadErrorsUncorrected } else { $null }
        WriteErrorsUncorrected = if ($null -ne $counter) { $counter.WriteErrorsUncorrected } else { $null }
        ReliabilityCountersAvailable = ($null -ne $counter)
    }
}
[pscustomobject]@{ available = ($disks.Count -gt 0); disks = @($rows) } | ConvertTo-Json -Depth 5 -Compress
"""

CRASH_SCRIPT = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$since = (Get-Date).AddDays(-30)
$items = @(Get-WinEvent -FilterHashtable @{ LogName='System'; Id=1001,17,18,19,20; StartTime=$since } -MaxEvents 100 |
    Where-Object { $_.ProviderName -match 'BugCheck|WER-SystemError|WHEA-Logger' } |
    Select-Object @{Name='time_created';Expression={$_.TimeCreated.ToString('o')}},
                  @{Name='event_id';Expression={$_.Id}},
                  @{Name='provider';Expression={$_.ProviderName}},
                  @{Name='level';Expression={$_.LevelDisplayName}},
                  @{Name='message';Expression={$_.Message}})
$memory = @(Get-WinEvent -FilterHashtable @{ LogName='System'; ProviderName='Microsoft-Windows-MemoryDiagnostics-Results'; StartTime=$since } -MaxEvents 10 |
    Select-Object @{Name='time_created';Expression={$_.TimeCreated.ToString('o')}},
                  @{Name='event_id';Expression={$_.Id}},
                  @{Name='message';Expression={$_.Message}})
[pscustomobject]@{ events = @($items); memory_test_results = @($memory) } | ConvertTo-Json -Depth 5 -Compress
"""


def _powershell_json(script: str, timeout: float = 12.0) -> Any:
    if platform.system() != "Windows":
        return None
    try:
        result = subprocess.run(
            ["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-Command", script],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode != 0 or not result.stdout.strip():
            return None
        return json.loads(result.stdout.strip())
    except (OSError, subprocess.SubprocessError, json.JSONDecodeError):
        return None


def _as_list(value: Any) -> list[Any]:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _safe_float(value: Any) -> float | None:
    if value is None or str(value).strip() in {"", "N/A", "-"}:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def collect_temperature_sensors(timeout: float = 3.0) -> dict[str, Any]:
    """Read temperature sensors exposed by LibreHardwareMonitor/OpenHardwareMonitor WMI."""
    payload = _powershell_json(CPU_SENSOR_SCRIPT, timeout=timeout)
    if not isinstance(payload, dict) or not payload.get("available"):
        return {
            "available": False,
            "source": None,
            "sensors": [],
            "note": (
                "Датчики CPU не обнаружены. Для температур CPU и материнской платы можно запустить "
                "LibreHardwareMonitor и включить доступ к WMI; без источника датчиков значение не угадывается."
            ),
        }

    sensors: list[dict[str, Any]] = []
    for item in _as_list(payload.get("sensors")):
        if not isinstance(item, dict):
            continue
        value = _safe_float(item.get("Value"))
        if value is None:
            continue
        name = str(item.get("Name") or "Temperature sensor")
        identifier = str(item.get("Identifier") or "")
        sensors.append({"name": name, "identifier": identifier, "temperature_c": round(value, 1)})

    cpu_available = any(
        any(token in (item["name"] + " " + item["identifier"]).casefold() for token in ("cpu", "package", "tctl", "tdie"))
        for item in sensors
    )
    return {
        "available": bool(sensors),
        "cpu_sensors_available": cpu_available,
        "source": payload.get("source"),
        "sensors": sensors[:40],
        "note": "Показания получены от стороннего источника датчиков; сравнивайте их с ограничениями производителя.",
    }


def collect_storage_health() -> dict[str, Any]:
    """Read Windows physical-disk health and available SMART/reliability counters."""
    payload = _powershell_json(STORAGE_SCRIPT)
    if not isinstance(payload, dict) or not payload.get("available"):
        return {
            "available": False,
            "disks": [],
            "note": "Windows Storage Management не вернул физические диски. SMART может быть недоступен для USB/RAID/некоторых NVMe-контроллеров.",
        }

    disks: list[dict[str, Any]] = []
    for item in _as_list(payload.get("disks")):
        if not isinstance(item, dict):
            continue
        size = _safe_float(item.get("SizeBytes"))
        disks.append({
            "name": str(item.get("FriendlyName") or item.get("Model") or "Unknown disk"),
            "model": str(item.get("Model") or ""),
            "serial_number": str(item.get("SerialNumber") or ""),
            "media_type": str(item.get("MediaType") or "Unknown"),
            "bus_type": str(item.get("BusType") or "Unknown"),
            "health_status": str(item.get("HealthStatus") or "Unknown"),
            "operational_status": str(item.get("OperationalStatus") or "Unknown"),
            "size_gb": round(size / (1024**3), 2) if size is not None else None,
            "temperature_c": _safe_float(item.get("TemperatureC")),
            "wear_percent": _safe_float(item.get("WearPercent")),
            "power_on_hours": _safe_float(item.get("PowerOnHours")),
            "read_errors_uncorrected": _safe_float(item.get("ReadErrorsUncorrected")),
            "write_errors_uncorrected": _safe_float(item.get("WriteErrorsUncorrected")),
            "reliability_counters_available": bool(item.get("ReliabilityCountersAvailable")),
        })
    return {
        "available": bool(disks),
        "disks": disks,
    }


def _extract_bugcheck_code(message: str) -> str | None:
    patterns = (
        r"bugcheck(?:\s+code)?\s*(?:was)?\s*[:=]?\s*(0x[0-9a-f]{1,8})",
        r"bugcheck.{0,100}?(0x[0-9a-f]{1,8})",
    )
    for pattern in patterns:
        match = re.search(pattern, message, flags=re.IGNORECASE | re.DOTALL)
        if match:
            return match.group(1).upper()
    return None


def _list_dump_files() -> list[dict[str, Any]]:
    if platform.system() != "Windows":
        return []
    system_root = Path(os.environ.get("SystemRoot", r"C:\Windows"))
    candidates: list[Path] = []
    minidump_dir = system_root / "Minidump"
    try:
        candidates.extend(minidump_dir.glob("*.dmp"))
    except OSError:
        pass
    memory_dump = system_root / "MEMORY.DMP"
    if memory_dump.exists():
        candidates.append(memory_dump)
    live_kernel_dir = system_root / "LiveKernelReports"
    try:
        candidates.extend(live_kernel_dir.rglob("*.dmp"))
    except OSError:
        pass

    def modified_timestamp(item: Path) -> float:
        try:
            return item.stat().st_mtime
        except OSError:
            return 0.0

    results: list[dict[str, Any]] = []
    for path in sorted(set(candidates), key=modified_timestamp, reverse=True)[:30]:
        try:
            stat = path.stat()
            results.append({
                "path": str(path),
                "name": path.name,
                "size_mb": round(stat.st_size / (1024**2), 2),
                "modified_at": datetime.fromtimestamp(stat.st_mtime).astimezone().isoformat(timespec="seconds"),
            })
        except OSError:
            continue
    return results


def collect_crash_diagnostics() -> dict[str, Any]:
    """List recent bugchecks, WHEA records and dump files without opening dump contents."""
    if platform.system() != "Windows":
        return {
            "available": False,
            "bugchecks": [],
            "whea_events": [],
            "memory_test_results": [],
            "dump_files": [],
            "note": "Анализ журналов и дампов доступен при запуске в Windows.",
        }

    payload = _powershell_json(CRASH_SCRIPT, timeout=15.0)
    if not isinstance(payload, dict):
        return {
            "available": False,
            "period_days": 30,
            "bugchecks": [],
            "whea_events": [],
            "memory_test_results": [],
            "dump_files": _list_dump_files(),
            "note": "Не удалось прочитать журнал Windows. Список дампов проверен отдельно по метаданным файлов.",
        }
    events = [item for item in _as_list(payload.get("events")) if isinstance(item, dict)]
    bugchecks: list[dict[str, Any]] = []
    whea_events: list[dict[str, Any]] = []
    for item in events:
        event_id = int(item.get("event_id") or 0)
        provider = str(item.get("provider") or "")
        message = str(item.get("message") or "")
        record = {
            "time_created": str(item.get("time_created") or ""),
            "event_id": event_id,
            "provider": provider,
            "level": str(item.get("level") or "Unknown"),
            "message": message[:1800],
        }
        if event_id == 1001 and re.search(r"BugCheck|WER-SystemError", provider, re.IGNORECASE):
            record["bugcheck_code"] = _extract_bugcheck_code(message)
            bugchecks.append(record)
        elif "WHEA-Logger" in provider and event_id in {17, 18, 19, 20}:
            whea_events.append(record)

    memory_results = [
        {
            "time_created": str(item.get("time_created") or ""),
            "event_id": int(item.get("event_id") or 0),
            "message": str(item.get("message") or "")[:1200],
        }
        for item in _as_list(payload.get("memory_test_results"))
        if isinstance(item, dict)
    ]
    return {
        "available": True,
        "period_days": 30,
        "bugchecks": bugchecks[:20],
        "whea_events": whea_events[:30],
        "memory_test_results": memory_results[:10],
        "dump_files": _list_dump_files(),
        "note": (
            "Список дампов получен по метаданным файлов; содержимое дампов не читалось. "
            "Kernel-Power 41 не включён в BugCheck, поскольку сам по себе не определяет причину перезапуска."
        ),
    }


def collect_memory_status() -> dict[str, Any]:
    """Report RAM/pagefile pressure; this does not run a destructive memory test."""
    memory = psutil.virtual_memory()
    swap = psutil.swap_memory()
    return {
        "physical_total_gb": round(memory.total / (1024**3), 2),
        "physical_available_gb": round(memory.available / (1024**3), 2),
        "physical_used_percent": round(memory.percent, 1),
        "pagefile_total_gb": round(swap.total / (1024**3), 2),
        "pagefile_used_gb": round(swap.used / (1024**3), 2),
        "pagefile_used_percent": round(swap.percent, 1),
        "note": "Это оценка нагрузки на память, а не проверка исправности модулей RAM. Для теста ячеек памяти используйте Windows Memory Diagnostic или загрузочный MemTest86.",
    }


def collect_hardware_health_report() -> dict[str, Any]:
    """Collect extended hardware health evidence using read-only interfaces."""
    # WMI, Storage Management and Event Log are queried concurrently so the UI
    # does not wait for each independent Windows provider one after another.
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="hd-health") as executor:
        sensors_future = executor.submit(collect_temperature_sensors)
        storage_future = executor.submit(collect_storage_health)
        crash_future = executor.submit(collect_crash_diagnostics)
        gpu = get_gpu_info(extended=True)
        memory = collect_memory_status()
        sensors = sensors_future.result()
        storage = storage_future.result()
        crash = crash_future.result()

    return {
        "collected_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "temperature_sensors": sensors,
        "gpu": gpu.__dict__ if gpu is not None else None,
        "storage": storage,
        "crash_diagnostics": crash,
        "memory": memory,
    }
