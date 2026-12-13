from hardware_doctor.core.auto_doctor import analyze_telemetry, build_auto_doctor_report, save_auto_doctor_report


def _sample(index, **values):
    base = {
        "timestamp": 1_000.0 + index,
        "collected_at": f"2026-12-06T10:00:{index:02d}+03:00",
        "cpu_usage_percent": 30.0,
        "cpu_temperature_c": 60.0,
        "cpu_frequency_mhz": 4200.0,
        "cpu_frequency_percent": 80.0,
        "ram_usage_percent": 55.0,
        "gpu_utilization_percent": 45.0,
        "gpu_temperature_c": 55.0,
        "gpu_memory_percent": 50.0,
        "gpu_power_w": 100.0,
        "gpu_core_clock_mhz": 2500.0,
        "gpu_memory_clock_mhz": 10000.0,
        "gpu_fan_percent": 35.0,
        "gpu_performance_state": "P2",
    }
    base.update(values)
    return base


def test_auto_doctor_reports_insufficient_data():
    report = analyze_telemetry([])
    assert report["status"] == "insufficient_data"
    assert report["samples"] == 0
    assert report["missing_data"]


def test_auto_doctor_detects_sustained_gpu_temperature():
    samples = [
        _sample(i, gpu_temperature_c=87.0, gpu_utilization_percent=92.0)
        for i in range(20)
    ]
    report = analyze_telemetry(samples)
    codes = {item["code"] for item in report["findings"]}
    assert "gpu_temperature_high" in codes
    assert report["status"] == "attention"


def test_auto_doctor_does_not_flag_zero_rpm_at_low_temperature():
    samples = [
        _sample(i, gpu_temperature_c=45.0, gpu_utilization_percent=5.0, gpu_fan_percent=0.0)
        for i in range(30)
    ]
    report = analyze_telemetry(samples)
    codes = {item["code"] for item in report["findings"]}
    assert "gpu_fan_zero_under_load" not in codes
    assert report["status"] == "ok"


def test_auto_doctor_detects_vram_and_ram_pressure():
    samples = [
        _sample(i, ram_usage_percent=97.0, gpu_memory_percent=98.0)
        for i in range(20)
    ]
    codes = {item["code"] for item in analyze_telemetry(samples)["findings"]}
    assert "ram_pressure" in codes
    assert "vram_pressure" in codes


def test_auto_doctor_detects_possible_cpu_clock_limitation_only_with_heat_and_load():
    samples = [
        _sample(
            i, cpu_temperature_c=94.0, cpu_usage_percent=95.0,
            cpu_frequency_percent=60.0,
        )
        for i in range(12)
    ]
    codes = {item["code"] for item in analyze_telemetry(samples)["findings"]}
    assert "possible_cpu_clock_limit" in codes


def test_auto_doctor_reports_missing_sensor_data_without_fabricating_values():
    samples = [
        _sample(i, cpu_temperature_c=None, cpu_frequency_mhz=None, gpu_fan_percent=None)
        for i in range(10)
    ]
    report = analyze_telemetry(samples)
    assert "Температура CPU" in report["missing_data"]
    assert report["metrics"]["cpu_temperature_c"]["max"] is None
    assert report["metrics"]["cpu_frequency_mhz"]["latest"] is None


def test_auto_doctor_report_exports_json_and_markdown(tmp_path):
    samples = [_sample(i) for i in range(12)]
    report = build_auto_doctor_report(samples, selected_interval_seconds=0.5)
    json_path, markdown_path = save_auto_doctor_report(report, tmp_path)
    assert json_path.exists()
    assert markdown_path.exists()
    assert '"report_type": "auto_doctor_session"' in json_path.read_text(encoding="utf-8")
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "Hardware Doctor" in markdown
    assert "Сводка показателей" in markdown
    assert "disclaimer" not in json_path.read_text(encoding="utf-8").lower()
    assert "interpretation_limit" not in json_path.read_text(encoding="utf-8").lower()
    assert "не гарантирует" not in markdown.lower()
    assert "корреляция не доказывает" not in markdown.lower()


def test_auto_doctor_report_uses_stable_filenames_inside_session_folder(tmp_path):
    samples = [_sample(i) for i in range(12)]
    report = build_auto_doctor_report(samples, selected_interval_seconds=1.0)
    first_json, first_markdown = save_auto_doctor_report(report, tmp_path)
    second_json, second_markdown = save_auto_doctor_report(report, tmp_path)

    assert first_json == second_json == tmp_path / "auto_doctor.json"
    assert first_markdown == second_markdown == tmp_path / "auto_doctor.md"


def test_qwen_analysis_is_saved_next_to_source_report(tmp_path):
    from hardware_doctor.core.reporting import save_ai_report_analysis

    json_path, markdown_path = save_ai_report_analysis(
        "## Итог\nСессия прошла штатно.", "qwen3:8b", tmp_path
    )
    payload = __import__("json").loads(json_path.read_text(encoding="utf-8"))
    assert payload["model"] == "qwen3:8b"
    assert payload["source_report"] == "auto_doctor.json"
    assert "Сессия прошла штатно" in markdown_path.read_text(encoding="utf-8")



def test_auto_doctor_detects_rapid_gpu_temperature_rise_under_load():
    samples = [
        _sample(i, gpu_temperature_c=45.0 + i * 0.8, gpu_utilization_percent=80.0)
        for i in range(20)
    ]
    report = analyze_telemetry(samples)
    codes = {item["code"] for item in report["findings"]}
    assert "gpu_rapid_temp_rise" in codes


def test_auto_doctor_includes_load_temperature_correlations():
    samples = [
        _sample(
            i,
            gpu_utilization_percent=float(i * 5),
            gpu_temperature_c=float(35 + i * 2),
            cpu_usage_percent=float(i * 4),
            cpu_temperature_c=float(40 + i * 1.5),
        )
        for i in range(12)
    ]
    report = analyze_telemetry(samples)
    assert report["correlations"]["gpu_load_vs_temperature"] == 1.0
    assert report["correlations"]["cpu_load_vs_temperature"] == 1.0
