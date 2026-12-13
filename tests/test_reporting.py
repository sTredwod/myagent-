import json

from hardware_doctor.core.diagnostics import analyze_snapshot
from hardware_doctor.core.reporting import build_report, save_json_report, save_markdown_report
from hardware_doctor.core.system_info import SystemSnapshot


def snapshot():
    return SystemSnapshot(
        collected_at="2026-12-06T10:00:00+03:00", computer_name="TEST-PC",
        operating_system="Windows", os_version="test", cpu_name="Test CPU",
        cpu_physical_cores=4, cpu_logical_cores=8, cpu_usage_percent=10.0,
        ram_total_gb=16.0, ram_used_gb=4.0, ram_usage_percent=25.0,
        disk_total_gb=500.0, disk_used_gb=200.0, disk_usage_percent=40.0,
        uptime_hours=2.0, gpu=None,
    )


def test_report_exports(tmp_path):
    system = snapshot()
    report = build_report(system, analyze_snapshot(system))
    json_path = save_json_report(report, tmp_path)
    md_path = save_markdown_report(report, tmp_path)
    assert json.loads(json_path.read_text(encoding="utf-8"))["system"]["computer_name"] == "TEST-PC"
    assert "Hardware Doctor" in md_path.read_text(encoding="utf-8")
    assert json_path.name == "diagnostics.json"
    assert md_path.name == "diagnostics.md"


def test_extended_hardware_health_report_exports_json_and_markdown(tmp_path):
    from hardware_doctor.core.reporting import build_hardware_health_export, save_hardware_health_markdown
    from hardware_doctor.core.diagnostics import analyze_hardware_health

    health = {
        "collected_at": "2026-12-06T12:00:00+03:00",
        "temperature_sensors": {"available": False, "cpu_sensors_available": False, "sensors": []},
        "gpu": {"name": "Test GPU", "temperature_c": 44.0},
        "storage": {"available": False, "disks": []},
        "crash_diagnostics": {"available": True, "bugchecks": [], "whea_events": [], "dump_files": []},
        "memory": {"physical_total_gb": 16.0, "physical_used_percent": 40.0},
    }
    findings = analyze_hardware_health(health)
    report = build_hardware_health_export(health, findings)
    json_path = save_json_report(report, tmp_path)
    md_path = save_hardware_health_markdown(report, tmp_path)
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    assert payload["report_type"] == "extended_hardware_health"
    assert payload["status_level"] == "unknown"
    assert json_path.name == "hardware_health.json"
    assert "disclaimer" not in payload
    markdown = md_path.read_text(encoding="utf-8")
    assert "Test GPU" in markdown
    assert "Недоступные источники" in markdown
    assert "не доказывает" not in markdown.lower()
    assert "режиме чтения" not in markdown.lower()


def test_basic_report_contains_no_disclaimer_boilerplate(tmp_path):
    system = snapshot()
    report = build_report(system, analyze_snapshot(system))
    assert "disclaimer" not in report

    md_path = save_markdown_report(report, tmp_path)
    markdown = md_path.read_text(encoding="utf-8").lower()
    assert "не гарантирует" not in markdown
    assert "не является окончательным диагнозом" not in markdown
