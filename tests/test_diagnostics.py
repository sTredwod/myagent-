from hardware_doctor.core.diagnostics import analyze_snapshot, overall_status
from hardware_doctor.core.system_info import GPUInfo, SystemSnapshot
from hardware_doctor.core.windows_events import WindowsEvent


def make_snapshot(**overrides):
    data = dict(
        collected_at="2026-12-06T10:00:00+03:00",
        computer_name="TEST-PC",
        operating_system="Windows",
        os_version="test",
        cpu_name="Test CPU",
        cpu_physical_cores=8,
        cpu_logical_cores=16,
        cpu_usage_percent=20.0,
        ram_total_gb=32.0,
        ram_used_gb=8.0,
        ram_usage_percent=25.0,
        disk_total_gb=1000.0,
        disk_used_gb=400.0,
        disk_usage_percent=40.0,
        uptime_hours=5.0,
        gpu=None,
    )
    data.update(overrides)
    return SystemSnapshot(**data)


def test_healthy_snapshot_has_no_findings():
    findings = analyze_snapshot(make_snapshot())
    assert findings == []
    assert overall_status(findings)[1] == "good"


def test_high_memory_creates_warning():
    snapshot = make_snapshot(ram_used_gb=30.0, ram_usage_percent=94.0)
    findings = analyze_snapshot(snapshot)
    assert any(item.category == "memory" for item in findings)
    assert overall_status(findings)[1] == "warning"


def test_hot_gpu_creates_critical_finding():
    gpu = GPUInfo(name="Test GPU", temperature_c=92.0)
    findings = analyze_snapshot(make_snapshot(gpu=gpu))
    assert any(item.category == "thermal" and item.severity == "critical" for item in findings)
    assert overall_status(findings)[1] == "critical"


def test_kernel_power_event_does_not_claim_root_cause():
    event = WindowsEvent("2026-12-06", 41, "Critical", "Microsoft-Windows-Kernel-Power", "Unexpected shutdown")
    findings = analyze_snapshot(make_snapshot(), [event])
    assert len(findings) == 1
    assert "не указывает на первопричину" in findings[0].evidence
