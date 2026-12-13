from datetime import datetime, timedelta, timezone

from hardware_doctor.core.telemetry import TelemetryStore, extract_cpu_temperature


def _sample(timestamp: float, **overrides):
    payload = {
        "timestamp": timestamp,
        "collected_at": datetime.fromtimestamp(timestamp, timezone.utc).isoformat(),
        "cpu_usage_percent": 25.0,
        "cpu_temperature_c": 55.0,
        "ram_usage_percent": 60.0,
        "gpu_utilization_percent": 40.0,
        "gpu_temperature_c": 48.0,
        "gpu_memory_percent": 35.0,
        "gpu_power_w": 90.0,
        "gpu_name": "NVIDIA Test GPU",
        "cpu_temperature_source": "root/LibreHardwareMonitor",
    }
    payload.update(overrides)
    return payload


def test_telemetry_store_persists_and_loads_samples(tmp_path):
    db_path = tmp_path / "telemetry.sqlite3"
    store = TelemetryStore(db_path=db_path)
    now = datetime.now(timezone.utc).timestamp()
    store.append(_sample(now))
    store.append(_sample(now + 1, cpu_usage_percent=80.0))

    rows = store.load_since(seconds=3600)
    assert len(rows) == 2
    assert rows[-1]["cpu_usage_percent"] == 80.0
    assert rows[-1]["gpu_name"] == "NVIDIA Test GPU"


def test_telemetry_summary_reports_min_max_average_and_missing_values(tmp_path):
    store = TelemetryStore(db_path=tmp_path / "telemetry.sqlite3")
    now = datetime.now(timezone.utc).timestamp()
    store.append(_sample(now, cpu_usage_percent=20.0, cpu_temperature_c=None))
    store.append(_sample(now + 1, cpu_usage_percent=80.0, cpu_temperature_c=None))

    summary = store.summarize(seconds=3600)
    assert summary["samples"] == 2
    assert summary["cpu_usage_percent"] == {"min": 20.0, "max": 80.0, "avg": 50.0, "latest": 80.0}
    assert summary["cpu_temperature_c"] == {"min": None, "max": None, "avg": None, "latest": None}


def test_telemetry_retention_prunes_old_samples(tmp_path):
    store = TelemetryStore(db_path=tmp_path / "telemetry.sqlite3", retention_days=7)
    now = datetime.now(timezone.utc)
    old = (now - timedelta(days=9)).timestamp()
    recent = now.timestamp()
    store.append(_sample(old))
    store.append(_sample(recent))

    removed = store.prune(now=now)
    rows = store.load_since(seconds=10 * 24 * 3600)
    assert removed == 1
    assert len(rows) == 1
    assert rows[0]["timestamp"] == recent


def test_telemetry_csv_export_writes_header_and_rows(tmp_path):
    store = TelemetryStore(db_path=tmp_path / "telemetry.sqlite3")
    now = datetime.now(timezone.utc).timestamp()
    store.append(_sample(now))
    output = store.export_csv(tmp_path / "out.csv", seconds=3600)

    content = output.read_text(encoding="utf-8-sig")
    assert "cpu_temperature_c" in content
    assert "NVIDIA Test GPU" in content


def test_cpu_temperature_prefers_package_sensor_and_never_uses_motherboard_sensor():
    report = {
        "sensors": [
            {"name": "Motherboard", "identifier": "/lpc/temperature/0", "temperature_c": 34.0},
            {"name": "CPU CCD1", "identifier": "/amdcpu/0/temperature/2", "temperature_c": 61.0},
            {"name": "CPU Package", "identifier": "/amdcpu/0/temperature/0", "temperature_c": 58.0},
        ]
    }
    assert extract_cpu_temperature(report) == 58.0


def test_cpu_temperature_is_missing_when_only_board_sensor_exists():
    report = {"sensors": [{"name": "System", "identifier": "/lpc/temperature/0", "temperature_c": 37.0}]}
    assert extract_cpu_temperature(report) is None


def test_agent_tools_expose_telemetry_history():
    from hardware_doctor.agent.tools import build_diagnostic_tools

    names = {getattr(tool, "__name__", "") for tool in build_diagnostic_tools()}
    assert "get_telemetry_history" in names


def test_live_telemetry_collector_normalizes_gpu_and_cpu_sensors(monkeypatch):
    import hardware_doctor.core.telemetry as telemetry

    class Memory:
        percent = 72.5

    class GPU:
        name = "NVIDIA Test GPU"
        utilization_percent = 55.0
        temperature_c = 63.0
        memory_used_mb = 4000.0
        memory_total_mb = 8000.0
        power_w = 120.0

    monkeypatch.setattr(telemetry.psutil, "virtual_memory", lambda: Memory())
    monkeypatch.setattr(telemetry.psutil, "cpu_percent", lambda interval=None: 31.0)
    monkeypatch.setattr(telemetry, "get_gpu_info", lambda **kwargs: GPU())
    monkeypatch.setattr(telemetry, "collect_temperature_sensors", lambda **kwargs: {
        "source": "root/LibreHardwareMonitor",
        "sensors": [{"name": "CPU Package", "identifier": "/amdcpu/0/temperature/0", "temperature_c": 67.0}],
    })

    sample = telemetry.collect_live_telemetry()
    assert sample["cpu_usage_percent"] == 31.0
    assert sample["cpu_temperature_c"] == 67.0
    assert sample["ram_usage_percent"] == 72.5
    assert sample["gpu_temperature_c"] == 63.0
    assert sample["gpu_memory_percent"] == 50.0
    assert sample["gpu_power_w"] == 120.0


def test_live_telemetry_keeps_unavailable_sensor_values_null(monkeypatch):
    import hardware_doctor.core.telemetry as telemetry

    class Memory:
        percent = 45.0

    monkeypatch.setattr(telemetry.psutil, "virtual_memory", lambda: Memory())
    monkeypatch.setattr(telemetry.psutil, "cpu_percent", lambda interval=None: 10.0)
    monkeypatch.setattr(telemetry, "get_gpu_info", lambda **kwargs: None)
    monkeypatch.setattr(telemetry, "collect_temperature_sensors", lambda **kwargs: {"sensors": []})

    sample = telemetry.collect_live_telemetry()
    assert sample["cpu_temperature_c"] is None
    assert sample["gpu_temperature_c"] is None
    assert sample["gpu_memory_percent"] is None


def test_supported_subsecond_intervals_convert_to_qt_milliseconds():
    from hardware_doctor.core.telemetry import (
        SUPPORTED_TELEMETRY_INTERVALS,
        format_telemetry_interval,
        interval_to_milliseconds,
    )

    assert SUPPORTED_TELEMETRY_INTERVALS[:4] == (0.5, 1.0, 2.0, 5.0)
    assert interval_to_milliseconds(0.5) == 500
    assert interval_to_milliseconds(1.0) == 1000
    assert interval_to_milliseconds(5.0) == 5000
    assert format_telemetry_interval(0.5) == "0,5 с"
    assert format_telemetry_interval(1.0) == "1 с"


def test_invalid_telemetry_interval_is_rejected():
    import pytest
    from hardware_doctor.core.telemetry import interval_to_milliseconds

    with pytest.raises(ValueError):
        interval_to_milliseconds(0)
    with pytest.raises(ValueError):
        interval_to_milliseconds(float("nan"))


def test_downsampling_preserves_local_peaks_and_endpoints():
    from hardware_doctor.core.telemetry import downsample_samples

    samples = [
        {"timestamp": float(index), "gpu_temperature_c": 100.0 if index == 47 else 40.0}
        for index in range(1000)
    ]
    reduced = downsample_samples(samples, "gpu_temperature_c", max_points=40)

    assert len(reduced) <= 42
    assert reduced[0]["timestamp"] == 0.0
    assert reduced[-1]["timestamp"] == 999.0
    assert max(item["gpu_temperature_c"] for item in reduced) == 100.0


def test_fast_telemetry_path_uses_cached_cpu_sensor_report(monkeypatch):
    import hardware_doctor.core.telemetry as telemetry

    class Memory:
        percent = 50.0

    class GPU:
        name = "NVIDIA Test GPU"
        utilization_percent = 20.0
        temperature_c = 45.0
        memory_used_mb = 1000.0
        memory_total_mb = 8000.0
        power_w = 70.0

    monkeypatch.setattr(telemetry.psutil, "virtual_memory", lambda: Memory())
    monkeypatch.setattr(telemetry.psutil, "cpu_percent", lambda interval=None: 15.0)
    monkeypatch.setattr(telemetry, "get_gpu_info", lambda **kwargs: GPU())
    monkeypatch.setattr(
        telemetry,
        "collect_temperature_sensors",
        lambda **kwargs: (_ for _ in ()).throw(AssertionError("slow WMI poll must not run in fast path")),
    )

    sample = telemetry.collect_live_telemetry(
        sensor_report={
            "source": "root/LibreHardwareMonitor",
            "sensors": [{"name": "CPU Package", "identifier": "/amdcpu/0/temperature/0", "temperature_c": 62.0}],
        },
        include_cpu_sensors=False,
    )
    assert sample["cpu_temperature_c"] == 62.0
    assert sample["gpu_temperature_c"] == 45.0


def test_telemetry_store_caps_sample_count(tmp_path):
    store = TelemetryStore(db_path=tmp_path / "telemetry.sqlite3", max_samples=100)
    now = datetime.now(timezone.utc).timestamp()
    for index in range(105):
        store.append(_sample(now + index))

    removed = store.prune()
    rows = store.load_since(seconds=3600, limit=500)
    assert removed == 5
    assert len(rows) == 100
    assert rows[0]["timestamp"] == now + 5


def test_load_since_spreads_rows_and_keeps_latest_when_over_limit(tmp_path):
    store = TelemetryStore(db_path=tmp_path / "telemetry.sqlite3")
    now = datetime.now(timezone.utc).timestamp()
    for index in range(101):
        store.append(_sample(now + index))

    rows = store.load_since(seconds=3600, limit=10)
    assert len(rows) <= 10
    assert rows[0]["timestamp"] == now
    assert rows[-1]["timestamp"] == now + 100
    assert rows == sorted(rows, key=lambda row: row["timestamp"])


def test_csv_export_keeps_all_retained_high_rate_samples(tmp_path):
    store = TelemetryStore(db_path=tmp_path / "telemetry.sqlite3", max_samples=100)
    now = datetime.now(timezone.utc).timestamp()
    for index in range(120):
        store.append(_sample(now + index))
    store.prune()

    output = store.export_csv(tmp_path / "full.csv", seconds=3600)
    lines = output.read_text(encoding="utf-8-sig").splitlines()
    assert len(lines) == 101  # header + all 100 retained rows



def test_telemetry_store_persists_extended_clock_and_fan_fields(tmp_path):
    store = TelemetryStore(db_path=tmp_path / "extended.sqlite3")
    now = datetime.now(timezone.utc).timestamp()
    store.append(_sample(
        now,
        cpu_frequency_mhz=4800.0,
        cpu_frequency_percent=87.3,
        gpu_core_clock_mhz=3000.0,
        gpu_memory_clock_mhz=14000.0,
        gpu_fan_percent=42.0,
        gpu_performance_state="P1",
    ))
    latest = store.latest()
    assert latest["cpu_frequency_mhz"] == 4800.0
    assert latest["gpu_core_clock_mhz"] == 3000.0
    assert latest["gpu_memory_clock_mhz"] == 14000.0
    assert latest["gpu_fan_percent"] == 42.0
    assert latest["gpu_performance_state"] == "P1"


def test_telemetry_store_migrates_existing_v09_database(tmp_path):
    import sqlite3

    db_path = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(db_path)
    connection.execute(
        """CREATE TABLE telemetry_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            timestamp REAL NOT NULL,
            collected_at TEXT NOT NULL,
            cpu_usage_percent REAL,
            cpu_temperature_c REAL,
            ram_usage_percent REAL,
            gpu_utilization_percent REAL,
            gpu_temperature_c REAL,
            gpu_memory_percent REAL,
            gpu_power_w REAL,
            gpu_name TEXT,
            cpu_temperature_source TEXT
        )"""
    )
    legacy_timestamp = datetime.now(timezone.utc).timestamp()
    connection.execute(
        """INSERT INTO telemetry_samples(
            timestamp, collected_at, cpu_usage_percent, gpu_name
        ) VALUES (?, ?, ?, ?)""",
        (legacy_timestamp, "legacy", 21.0, "Legacy GPU"),
    )
    connection.commit()
    connection.close()

    store = TelemetryStore(db_path=db_path)
    store.append(_sample(
        datetime.now(timezone.utc).timestamp(),
        gpu_core_clock_mhz=3100.0,
        gpu_performance_state="P0",
    ))
    latest = store.latest()
    assert latest["gpu_core_clock_mhz"] == 3100.0
    assert latest["gpu_performance_state"] == "P0"
    rows = store.load_since(seconds=3600, limit=10)
    assert any(row["gpu_name"] == "Legacy GPU" and row["cpu_usage_percent"] == 21.0 for row in rows)



def test_live_telemetry_collects_cpu_frequency_and_gpu_clocks(monkeypatch):
    import hardware_doctor.core.telemetry as telemetry

    class Memory:
        percent = 55.0

    class Frequency:
        current = 4400.0
        max = 5500.0

    class GPU:
        name = "NVIDIA Test GPU"
        utilization_percent = 75.0
        temperature_c = 66.0
        memory_used_mb = 5000.0
        memory_total_mb = 10000.0
        power_w = 150.0
        core_clock_mhz = 3000.0
        memory_clock_mhz = 14000.0
        fan_percent = 45.0
        performance_state = "P1"

    monkeypatch.setattr(telemetry.psutil, "virtual_memory", lambda: Memory())
    monkeypatch.setattr(telemetry.psutil, "cpu_percent", lambda interval=None: 50.0)
    monkeypatch.setattr(telemetry.psutil, "cpu_freq", lambda: Frequency())
    monkeypatch.setattr(telemetry, "get_gpu_info", lambda **kwargs: GPU())
    monkeypatch.setattr(telemetry, "collect_temperature_sensors", lambda **kwargs: {"sensors": []})

    sample = telemetry.collect_live_telemetry()
    assert sample["cpu_frequency_mhz"] == 4400.0
    assert sample["cpu_frequency_percent"] == 80.0
    assert sample["gpu_core_clock_mhz"] == 3000.0
    assert sample["gpu_memory_clock_mhz"] == 14000.0
    assert sample["gpu_fan_percent"] == 45.0
    assert sample["gpu_performance_state"] == "P1"
