from hardware_doctor.core.diagnostics import analyze_hardware_health, assess_hardware_health
from hardware_doctor.core.hardware_health import (
    _extract_bugcheck_code,
    collect_crash_diagnostics,
    collect_storage_health,
)


def test_extract_bugcheck_code_from_windows_event_message():
    message = "The computer has rebooted from a bugcheck. The bugcheck was: 0x0000009f (0x0000000000000003)."
    assert _extract_bugcheck_code(message) == "0X0000009F"


def test_extract_bugcheck_code_returns_none_when_absent():
    assert _extract_bugcheck_code("The system shut down unexpectedly.") is None


def test_hardware_health_flags_windows_reported_unhealthy_disk():
    report = {
        "temperature_sensors": {"sensors": []},
        "storage": {
            "disks": [{
                "name": "NVMe test drive",
                "health_status": "Unhealthy",
                "operational_status": "Unhealthy",
                "wear_percent": 20,
                "read_errors_uncorrected": 0,
                "write_errors_uncorrected": 0,
            }]
        },
        "crash_diagnostics": {"bugchecks": [], "whea_events": []},
    }
    findings = analyze_hardware_health(report)
    assert any(item.category == "storage_health" and item.severity == "critical" for item in findings)


def test_hardware_health_flags_bugcheck_and_whea18():
    report = {
        "temperature_sensors": {"sensors": []},
        "storage": {"disks": []},
        "crash_diagnostics": {
            "bugchecks": [{"time_created": "today", "bugcheck_code": "0X0000009F", "provider": "BugCheck"}],
            "whea_events": [{"time_created": "today", "event_id": 18, "message": "hardware error"}],
        },
    }
    findings = analyze_hardware_health(report)
    assert any(item.category == "bsod" and "0X0000009F" in item.evidence for item in findings)
    assert any(item.category == "whea" and item.severity == "critical" for item in findings)


def test_storage_health_is_gracefully_unavailable_off_windows(monkeypatch):
    import hardware_doctor.core.hardware_health as health
    monkeypatch.setattr(health.platform, "system", lambda: "Linux")
    result = collect_storage_health()
    assert result["available"] is False
    assert result["disks"] == []


def test_crash_diagnostics_is_gracefully_unavailable_off_windows(monkeypatch):
    import hardware_doctor.core.hardware_health as health
    monkeypatch.setattr(health.platform, "system", lambda: "Linux")
    result = collect_crash_diagnostics()
    assert result["available"] is False
    assert result["dump_files"] == []


def test_storage_health_normalizes_windows_reliability_counters(monkeypatch):
    import hardware_doctor.core.hardware_health as health

    monkeypatch.setattr(health.platform, "system", lambda: "Windows")
    monkeypatch.setattr(health, "_powershell_json", lambda script, timeout=12.0: {
        "available": True,
        "disks": [{
            "FriendlyName": "Test NVMe",
            "Model": "Test Model",
            "MediaType": "SSD",
            "BusType": "NVMe",
            "HealthStatus": "Healthy",
            "OperationalStatus": "OK",
            "SizeBytes": 1000000000000,
            "TemperatureC": 42,
            "WearPercent": 7,
            "PowerOnHours": 1000,
            "ReadErrorsUncorrected": 0,
            "WriteErrorsUncorrected": 0,
            "ReliabilityCountersAvailable": True,
        }],
    })
    result = health.collect_storage_health()
    assert result["available"] is True
    assert result["disks"][0]["name"] == "Test NVMe"
    assert result["disks"][0]["wear_percent"] == 7.0
    assert result["disks"][0]["temperature_c"] == 42.0


def test_temperature_sensor_data_is_normalized(monkeypatch):
    import hardware_doctor.core.hardware_health as health

    monkeypatch.setattr(health.platform, "system", lambda: "Windows")
    monkeypatch.setattr(health, "_powershell_json", lambda script, timeout=12.0: {
        "available": True,
        "source": "root/LibreHardwareMonitor",
        "sensors": [{
            "Name": "CPU Package",
            "Identifier": "/amdcpu/0/temperature/0",
            "SensorType": "Temperature",
            "Value": 63.5,
        }],
    })
    result = health.collect_temperature_sensors()
    assert result["available"] is True
    assert result["sensors"][0]["temperature_c"] == 63.5


def test_hardware_health_report_flags_cpu_temperature_and_wear():
    report = {
        "temperature_sensors": {
            "source": "root/LibreHardwareMonitor",
            "sensors": [{"name": "CPU Package", "identifier": "/amdcpu/0/temperature/0", "temperature_c": 96.0}],
        },
        "storage": {
            "disks": [{
                "name": "Test SSD", "health_status": "Healthy", "operational_status": "OK",
                "wear_percent": 96, "read_errors_uncorrected": 0, "write_errors_uncorrected": 0,
            }]
        },
        "crash_diagnostics": {"bugchecks": [], "whea_events": []},
    }
    findings = analyze_hardware_health(report)
    assert any(item.category == "thermal_cpu" for item in findings)
    assert any(item.category == "storage_wear" for item in findings)


def test_health_assessment_does_not_claim_healthy_when_sources_are_missing():
    report = {
        "temperature_sensors": {"available": False, "cpu_sensors_available": False, "sensors": []},
        "storage": {"available": False, "disks": []},
        "crash_diagnostics": {"available": False, "bugchecks": [], "whea_events": []},
        "gpu": None,
    }
    assessment = assess_hardware_health(report, [])
    assert assessment["severity"] == "unknown"
    assert "список физических накопителей" in assessment["missing_data"]
    assert "телеметрия NVIDIA" in assessment["missing_data"]


def test_health_assessment_reports_missing_smart_counters():
    report = {
        "temperature_sensors": {"cpu_sensors_available": True, "sensors": []},
        "storage": {"available": True, "disks": [{"reliability_counters_available": False}]},
        "crash_diagnostics": {"available": True, "bugchecks": [], "whea_events": []},
        "gpu": {"temperature_c": 40},
    }
    assessment = assess_hardware_health(report, [])
    assert "SMART/Storage Reliability counters накопителей" in assessment["missing_data"]
    assert assessment["severity"] == "unknown"


def test_nvidia_high_rate_fields_are_collected_in_single_query(monkeypatch):
    import hardware_doctor.core.system_info as system_info

    monkeypatch.setattr(system_info.shutil, "which", lambda _: "nvidia-smi.exe")
    calls = []

    class Result:
        returncode = 0
        stderr = ""

        def __init__(self, stdout):
            self.stdout = stdout

    def fake_run(args, **kwargs):
        query_arg = next((arg for arg in args if arg.startswith("--query-gpu=")), "")
        field = query_arg.split("=", 1)[1]
        calls.append(field)
        if "clocks.mem" in field:
            return Result("NVIDIA Test, 44, 30, 2000, 12000, 120, 1800, 7000, 35, P2\n")
        if field == "power.limit":
            return Result("250\n")
        if field == "temperature.memory":
            return Result("N/A\n")
        return Result("NVIDIA Test, 44, 30, 2000, 12000, 120, 1800\n")

    monkeypatch.setattr(system_info.subprocess, "run", fake_run)
    basic = system_info.get_gpu_info()
    assert basic is not None
    assert basic.memory_clock_mhz == 7000
    assert basic.fan_percent == 35
    assert basic.performance_state == "P2"
    assert len(calls) == 1

    calls.clear()
    extended = system_info.get_gpu_info(extended=True)
    assert extended is not None
    assert extended.memory_clock_mhz == 7000
    assert extended.fan_percent == 35
    assert extended.power_limit_w == 250
    assert extended.memory_temperature_c is None
    assert extended.performance_state == "P2"
    assert len(calls) == 3
