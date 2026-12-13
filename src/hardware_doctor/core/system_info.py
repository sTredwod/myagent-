"""Read-only collection of basic PC telemetry."""
from __future__ import annotations

import csv
import io
import platform
import shutil
import subprocess
import time
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import psutil


@dataclass
class GPUInfo:
    name: str
    temperature_c: float | None = None
    utilization_percent: float | None = None
    memory_used_mb: float | None = None
    memory_total_mb: float | None = None
    power_w: float | None = None
    core_clock_mhz: float | None = None
    memory_clock_mhz: float | None = None
    fan_percent: float | None = None
    power_limit_w: float | None = None
    memory_temperature_c: float | None = None
    performance_state: str | None = None


@dataclass
class SystemSnapshot:
    collected_at: str
    computer_name: str
    operating_system: str
    os_version: str
    cpu_name: str
    cpu_physical_cores: int | None
    cpu_logical_cores: int
    cpu_usage_percent: float
    ram_total_gb: float
    ram_used_gb: float
    ram_usage_percent: float
    disk_total_gb: float
    disk_used_gb: float
    disk_usage_percent: float
    uptime_hours: float
    gpu: GPUInfo | None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _round(value: float, digits: int = 1) -> float:
    return round(float(value), digits)


def get_gpu_info(timeout: float = 3.0, extended: bool = False) -> GPUInfo | None:
    """Read NVIDIA telemetry through nvidia-smi, if available."""
    executable = shutil.which("nvidia-smi")
    if not executable:
        return None

    base_query = (
        "name,temperature.gpu,utilization.gpu,memory.used,memory.total,"
        "power.draw,clocks.gr"
    )
    extended_query = base_query + ",clocks.mem,fan.speed,pstate"
    try:
        result = subprocess.run(
            [executable, f"--query-gpu={extended_query}", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
            encoding="utf-8",
            errors="replace",
        )
        if result.returncode != 0 or not result.stdout.strip():
            # Older drivers may not expose every optional field; retain core telemetry.
            result = subprocess.run(
                [executable, f"--query-gpu={base_query}", "--format=csv,noheader,nounits"],
                capture_output=True,
                text=True,
                timeout=timeout,
                check=False,
                encoding="utf-8",
                errors="replace",
            )
        if result.returncode != 0 or not result.stdout.strip():
            return None
        row = next(csv.reader(io.StringIO(result.stdout)))
        row = [item.strip() for item in row]
        if len(row) < 7:
            return None

        def number(value: str) -> float | None:
            if not value or value.upper() in {"N/A", "[N/A]", "NOT SUPPORTED"}:
                return None
            try:
                return float(value)
            except ValueError:
                return None

        def optional_field(field: str) -> str | None:
            try:
                extra = subprocess.run(
                    [executable, f"--query-gpu={field}", "--format=csv,noheader,nounits"],
                    capture_output=True,
                    text=True,
                    timeout=min(timeout, 1.0),
                    check=False,
                    encoding="utf-8",
                    errors="replace",
                )
                if extra.returncode == 0 and extra.stdout.strip():
                    return extra.stdout.strip().splitlines()[0].strip()
            except (OSError, subprocess.SubprocessError):
                return None
            return None

        # These fields are queried in the same nvidia-smi process to keep high-rate
        # telemetry inexpensive. Unsupported values are reported as None.
        memory_clock_mhz = number(row[7]) if len(row) > 7 else None
        fan_percent = number(row[8]) if len(row) > 8 else None
        performance_state = row[9] if len(row) > 9 and row[9].upper() not in {"N/A", "[N/A]"} else None
        extras = {
            "memory_clock_mhz": memory_clock_mhz,
            "fan_percent": fan_percent,
            "performance_state": performance_state,
        }
        if extended:
            extras.update({
                "power_limit_w": number(optional_field("power.limit") or ""),
                "memory_temperature_c": number(optional_field("temperature.memory") or ""),
            })

        return GPUInfo(
            name=row[0],
            temperature_c=number(row[1]),
            utilization_percent=number(row[2]),
            memory_used_mb=number(row[3]),
            memory_total_mb=number(row[4]),
            power_w=number(row[5]),
            core_clock_mhz=number(row[6]),
            **extras,
        )
    except (OSError, subprocess.SubprocessError, csv.Error, StopIteration):
        return None


def collect_system_snapshot() -> SystemSnapshot:
    """Collect a lightweight snapshot. No settings are changed."""
    memory = psutil.virtual_memory()
    root = Path.home().anchor or "/"
    try:
        disk = psutil.disk_usage(root)
    except (OSError, PermissionError):
        disk = psutil.disk_usage(str(Path.home()))

    boot_timestamp = psutil.boot_time()
    uptime_hours = max(0.0, (time.time() - boot_timestamp) / 3600.0)

    return SystemSnapshot(
        collected_at=datetime.now().astimezone().isoformat(timespec="seconds"),
        computer_name=platform.node() or "Unknown",
        operating_system=platform.system(),
        os_version=platform.version(),
        cpu_name=platform.processor() or platform.machine() or "Unknown CPU",
        cpu_physical_cores=psutil.cpu_count(logical=False),
        cpu_logical_cores=psutil.cpu_count(logical=True) or 1,
        cpu_usage_percent=_round(psutil.cpu_percent(interval=0.35)),
        ram_total_gb=_round(memory.total / (1024**3), 2),
        ram_used_gb=_round(memory.used / (1024**3), 2),
        ram_usage_percent=_round(memory.percent),
        disk_total_gb=_round(disk.total / (1024**3), 2),
        disk_used_gb=_round(disk.used / (1024**3), 2),
        disk_usage_percent=_round(disk.percent),
        uptime_hours=_round(uptime_hours, 2),
        gpu=get_gpu_info(),
    )
