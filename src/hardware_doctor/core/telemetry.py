"""Lightweight live telemetry collection and local SQLite history."""
from __future__ import annotations

import csv
import math
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Iterator

import psutil

from hardware_doctor.core.hardware_health import collect_temperature_sensors
from hardware_doctor.core.paths import get_database_path
from hardware_doctor.core.system_info import get_gpu_info


SUPPORTED_TELEMETRY_INTERVALS = (0.5, 1.0, 2.0, 5.0, 10.0, 30.0, 60.0)
MAX_TELEMETRY_SAMPLES = 250_000
MAX_CHART_POINTS = 2_400
CPU_SENSOR_REFRESH_SECONDS = 5.0


def interval_to_milliseconds(seconds: float) -> int:
    """Convert a positive sampling interval to Qt's millisecond timer units."""
    value = float(seconds)
    if not math.isfinite(value) or value < 0.1 or value > 3600:
        raise ValueError("Интервал должен находиться в диапазоне от 0,1 до 3600 секунд")
    return max(100, int(round(value * 1000)))


def format_telemetry_interval(seconds: float) -> str:
    """Format an interval compactly for Russian UI labels."""
    value = float(seconds)
    if value < 1:
        number = f"{value:.1f}".replace(".", ",")
    elif value.is_integer():
        number = str(int(value))
    else:
        number = f"{value:.1f}".replace(".", ",")
    return f"{number} с"


def downsample_samples(
    samples: list[dict[str, Any]], field: str, max_points: int = MAX_CHART_POINTS
) -> list[dict[str, Any]]:
    """Reduce chart data while preserving local minima/maxima in each time bucket."""
    if max_points < 2:
        raise ValueError("max_points должен быть не меньше 2")
    count = len(samples)
    if count <= max_points:
        return list(samples)

    bucket_count = max(1, max_points // 2)
    bucket_size = max(1, math.ceil(count / bucket_count))
    selected_indices: set[int] = {0, count - 1}

    for start in range(0, count, bucket_size):
        end = min(count, start + bucket_size)
        candidates: list[tuple[int, float]] = []
        for index in range(start, end):
            value = _number(samples[index].get(field))
            if value is not None:
                candidates.append((index, value))
        if candidates:
            selected_indices.add(min(candidates, key=lambda item: item[1])[0])
            selected_indices.add(max(candidates, key=lambda item: item[1])[0])
        else:
            selected_indices.add(start)

    return [samples[index] for index in sorted(selected_indices)]


TELEMETRY_FIELDS = (
    "cpu_usage_percent",
    "cpu_temperature_c",
    "cpu_frequency_mhz",
    "cpu_frequency_percent",
    "ram_usage_percent",
    "gpu_utilization_percent",
    "gpu_temperature_c",
    "gpu_memory_percent",
    "gpu_power_w",
    "gpu_core_clock_mhz",
    "gpu_memory_clock_mhz",
    "gpu_fan_percent",
)
TELEMETRY_TEXT_FIELDS = ("gpu_performance_state",)


def _number(value: Any) -> float | None:
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def extract_cpu_temperature(sensor_report: dict[str, Any] | None) -> float | None:
    """Return the hottest clearly CPU-related sensor, never a motherboard guess."""
    if not isinstance(sensor_report, dict):
        return None
    candidates: list[float] = []
    preferred: list[float] = []
    for sensor in sensor_report.get("sensors", []):
        if not isinstance(sensor, dict):
            continue
        label = f"{sensor.get('name', '')} {sensor.get('identifier', '')}".casefold()
        if not any(token in label for token in ("cpu", "package", "tctl", "tdie", "/amdcpu/", "/intelcpu/")):
            continue
        value = _number(sensor.get("temperature_c"))
        if value is None:
            continue
        candidates.append(value)
        if any(token in label for token in ("package", "tctl", "tdie")):
            preferred.append(value)
    values = preferred or candidates
    return round(max(values), 1) if values else None


def collect_live_telemetry(
    sensor_report: dict[str, Any] | None = None,
    *,
    include_cpu_sensors: bool = True,
    gpu_timeout: float = 1.0,
) -> dict[str, Any]:
    """Collect one read-only sample; slow CPU sensor polling can be supplied separately."""
    memory = psutil.virtual_memory()
    gpu = get_gpu_info(timeout=max(0.25, float(gpu_timeout)), extended=False)
    try:
        frequency = psutil.cpu_freq()
    except (AttributeError, OSError, RuntimeError):
        frequency = None
    cpu_frequency_mhz = _number(getattr(frequency, "current", None)) if frequency else None
    cpu_frequency_max_mhz = _number(getattr(frequency, "max", None)) if frequency else None
    cpu_frequency_percent = (
        round(cpu_frequency_mhz / cpu_frequency_max_mhz * 100.0, 1)
        if cpu_frequency_mhz is not None and cpu_frequency_max_mhz and cpu_frequency_max_mhz > 0
        else None
    )
    if sensor_report is None and include_cpu_sensors:
        sensors = collect_temperature_sensors(timeout=3.0)
    else:
        sensors = sensor_report if isinstance(sensor_report, dict) else {"sensors": []}
    now = datetime.now().astimezone()
    gpu_memory_percent = None
    if gpu and gpu.memory_total_mb and gpu.memory_total_mb > 0 and gpu.memory_used_mb is not None:
        gpu_memory_percent = round(gpu.memory_used_mb / gpu.memory_total_mb * 100.0, 1)

    return {
        "timestamp": now.timestamp(),
        "collected_at": now.isoformat(timespec="milliseconds"),
        "cpu_usage_percent": round(psutil.cpu_percent(interval=None), 1),
        "cpu_temperature_c": extract_cpu_temperature(sensors),
        "cpu_frequency_mhz": cpu_frequency_mhz,
        "cpu_frequency_percent": cpu_frequency_percent,
        "ram_usage_percent": round(memory.percent, 1),
        "gpu_utilization_percent": _number(gpu.utilization_percent) if gpu else None,
        "gpu_temperature_c": _number(gpu.temperature_c) if gpu else None,
        "gpu_memory_percent": gpu_memory_percent,
        "gpu_power_w": _number(gpu.power_w) if gpu else None,
        "gpu_core_clock_mhz": _number(getattr(gpu, "core_clock_mhz", None)) if gpu else None,
        "gpu_memory_clock_mhz": _number(getattr(gpu, "memory_clock_mhz", None)) if gpu else None,
        "gpu_fan_percent": _number(getattr(gpu, "fan_percent", None)) if gpu else None,
        "gpu_performance_state": getattr(gpu, "performance_state", None) if gpu else None,
        "gpu_name": gpu.name if gpu else None,
        "cpu_temperature_source": sensors.get("source") if isinstance(sensors, dict) else None,
    }


class TelemetryStore:
    """Persistent time-series store sharing the app's local SQLite database."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        retention_days: int = 7,
        max_samples: int = MAX_TELEMETRY_SAMPLES,
    ) -> None:
        self.db_path = Path(db_path) if db_path else get_database_path()
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.retention_days = max(1, int(retention_days))
        self.max_samples = max(100, int(max_samples))
        self._insert_count = 0
        self._initialize()
        self.prune()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.db_path, timeout=20)
        connection.row_factory = sqlite3.Row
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
                """CREATE TABLE IF NOT EXISTS telemetry_samples (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp REAL NOT NULL,
                    collected_at TEXT NOT NULL,
                    cpu_usage_percent REAL,
                    cpu_temperature_c REAL,
                    cpu_frequency_mhz REAL,
                    cpu_frequency_percent REAL,
                    ram_usage_percent REAL,
                    gpu_utilization_percent REAL,
                    gpu_temperature_c REAL,
                    gpu_memory_percent REAL,
                    gpu_power_w REAL,
                    gpu_core_clock_mhz REAL,
                    gpu_memory_clock_mhz REAL,
                    gpu_fan_percent REAL,
                    gpu_performance_state TEXT,
                    gpu_name TEXT,
                    cpu_temperature_source TEXT
                )"""
            )
            # Migrate databases created by earlier Hardware Doctor versions in place.
            existing_columns = {
                str(row["name"]) for row in connection.execute("PRAGMA table_info(telemetry_samples)").fetchall()
            }
            migrations = {
                "cpu_frequency_mhz": "REAL",
                "cpu_frequency_percent": "REAL",
                "gpu_core_clock_mhz": "REAL",
                "gpu_memory_clock_mhz": "REAL",
                "gpu_fan_percent": "REAL",
                "gpu_performance_state": "TEXT",
            }
            for column, column_type in migrations.items():
                if column not in existing_columns:
                    connection.execute(f"ALTER TABLE telemetry_samples ADD COLUMN {column} {column_type}")
            connection.execute(
                "CREATE INDEX IF NOT EXISTS idx_telemetry_timestamp ON telemetry_samples(timestamp)"
            )

    def append(self, sample: dict[str, Any]) -> int:
        timestamp = _number(sample.get("timestamp"))
        if timestamp is None:
            timestamp = datetime.now().astimezone().timestamp()
        collected_at = str(sample.get("collected_at") or datetime.fromtimestamp(timestamp).astimezone().isoformat(timespec="seconds"))
        values = [_number(sample.get(field)) for field in TELEMETRY_FIELDS]
        text_values = [str(sample.get(field) or "") or None for field in TELEMETRY_TEXT_FIELDS]
        with self._connection() as connection:
            columns = (
                "timestamp", "collected_at", *TELEMETRY_FIELDS, *TELEMETRY_TEXT_FIELDS,
                "gpu_name", "cpu_temperature_source",
            )
            placeholders = ", ".join("?" for _ in columns)
            cursor = connection.execute(
                f"INSERT INTO telemetry_samples({', '.join(columns)}) VALUES ({placeholders})",
                (
                    timestamp, collected_at, *values, *text_values,
                    str(sample.get("gpu_name") or "") or None,
                    str(sample.get("cpu_temperature_source") or "") or None,
                ),
            )
            sample_id = int(cursor.lastrowid)
        self._insert_count += 1
        if self._insert_count % 100 == 0:
            self.prune()
        return sample_id

    def load_since(self, seconds: int = 3600, limit: int = 2000) -> list[dict[str, Any]]:
        """Load a time-spread sample set so long high-frequency sessions stay chartable."""
        seconds = max(1, int(seconds))
        limit = max(1, min(int(limit), self.max_samples))
        cutoff = datetime.now().astimezone().timestamp() - seconds
        with self._connection() as connection:
            total_row = connection.execute(
                "SELECT COUNT(*) AS count FROM telemetry_samples WHERE timestamp >= ?", (cutoff,)
            ).fetchone()
            total = int(total_row["count"] if total_row else 0)
            if total <= limit:
                rows = connection.execute(
                    "SELECT * FROM telemetry_samples WHERE timestamp >= ? ORDER BY timestamp ASC, id ASC",
                    (cutoff,),
                ).fetchall()
            elif limit == 1:
                rows = connection.execute(
                    "SELECT * FROM telemetry_samples WHERE timestamp >= ? ORDER BY timestamp DESC, id DESC LIMIT 1",
                    (cutoff,),
                ).fetchall()
            else:
                step = max(1, math.ceil((total - 1) / (limit - 1)))
                rows = connection.execute(
                    """WITH ranked AS (
                           SELECT *, ROW_NUMBER() OVER (ORDER BY timestamp ASC, id ASC) AS rn,
                                  COUNT(*) OVER () AS total_count
                           FROM telemetry_samples WHERE timestamp >= ?
                       )
                       SELECT * FROM ranked
                       WHERE ((rn - 1) % ?) = 0 OR rn = total_count
                       ORDER BY timestamp ASC, id ASC""",
                    (cutoff, step),
                ).fetchall()
        return [dict(row) for row in rows]

    def latest(self) -> dict[str, Any] | None:
        with self._connection() as connection:
            row = connection.execute(
                "SELECT * FROM telemetry_samples ORDER BY timestamp DESC LIMIT 1"
            ).fetchone()
        return dict(row) if row else None

    def count_since(self, seconds: int = 86400) -> int:
        cutoff = datetime.now().astimezone().timestamp() - max(1, int(seconds))
        with self._connection() as connection:
            row = connection.execute(
                "SELECT COUNT(*) AS count FROM telemetry_samples WHERE timestamp >= ?",
                (cutoff,),
            ).fetchone()
        return int(row["count"] if row else 0)

    def prune(self, now: datetime | None = None) -> int:
        """Apply both age-based retention and a hard row cap for high-rate sampling."""
        reference = now or datetime.now().astimezone()
        cutoff = (reference - timedelta(days=self.retention_days)).timestamp()
        with self._connection() as connection:
            cursor = connection.execute("DELETE FROM telemetry_samples WHERE timestamp < ?", (cutoff,))
            removed = max(0, int(cursor.rowcount))
            count_row = connection.execute("SELECT COUNT(*) AS count FROM telemetry_samples").fetchone()
            excess = max(0, int(count_row["count"] if count_row else 0) - self.max_samples)
            if excess:
                capped = connection.execute(
                    """DELETE FROM telemetry_samples WHERE id IN (
                           SELECT id FROM telemetry_samples ORDER BY timestamp ASC, id ASC LIMIT ?
                       )""",
                    (excess,),
                )
                removed += max(0, int(capped.rowcount))
            return removed

    def export_csv(self, path: str | Path, seconds: int = 86400) -> Path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        # CSV is a data export, not a chart: keep every retained sample in the selected period.
        rows = self.load_since(seconds=seconds, limit=self.max_samples)
        columns = (
            "collected_at", "cpu_usage_percent", "cpu_temperature_c", "cpu_frequency_mhz",
            "cpu_frequency_percent", "ram_usage_percent", "gpu_utilization_percent",
            "gpu_temperature_c", "gpu_memory_percent", "gpu_power_w", "gpu_core_clock_mhz",
            "gpu_memory_clock_mhz", "gpu_fan_percent", "gpu_performance_state",
            "gpu_name", "cpu_temperature_source",
        )
        with destination.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=columns, extrasaction="ignore")
            writer.writeheader()
            writer.writerows(rows)
        return destination

    def summarize(self, seconds: int = 3600) -> dict[str, Any]:
        rows = self.load_since(seconds=seconds, limit=50000)
        summary: dict[str, Any] = {"samples": len(rows), "period_seconds": max(1, int(seconds))}
        for field in TELEMETRY_FIELDS:
            values = [value for row in rows if (value := _number(row.get(field))) is not None]
            summary[field] = {
                "min": round(min(values), 1) if values else None,
                "max": round(max(values), 1) if values else None,
                "avg": round(sum(values) / len(values), 1) if values else None,
                "latest": round(values[-1], 1) if values else None,
            }
        if rows:
            summary["from"] = rows[0]["collected_at"]
            summary["to"] = rows[-1]["collected_at"]
            summary["gpu_performance_state_latest"] = rows[-1].get("gpu_performance_state")
        return summary
