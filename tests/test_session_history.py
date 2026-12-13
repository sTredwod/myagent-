import json
from datetime import datetime

from hardware_doctor.core.session_history import (
    build_session_trend_samples,
    compare_auto_doctor_reports,
    discover_auto_doctor_sessions,
    load_auto_doctor_report,
)


def _report(created_at, *, gpu_temp_avg, gpu_temp_max, ram_avg, samples=10, duration=30):
    return {
        "application": "Hardware Doctor",
        "report_type": "auto_doctor_session",
        "report_created_at": created_at,
        "analysis": {
            "status": "ok",
            "samples": samples,
            "duration_seconds": duration,
            "metrics": {
                "gpu_temperature_c": {
                    "min": gpu_temp_avg - 5,
                    "max": gpu_temp_max,
                    "avg": gpu_temp_avg,
                    "latest": gpu_temp_avg,
                },
                "ram_usage_percent": {
                    "min": ram_avg - 5,
                    "max": ram_avg + 10,
                    "avg": ram_avg,
                    "latest": ram_avg,
                },
            },
        },
        "samples": [],
    }


def _write_session(root, folder, report, *, qwen=False):
    directory = root / folder
    directory.mkdir(parents=True)
    (directory / "auto_doctor.json").write_text(
        json.dumps(report, ensure_ascii=False), encoding="utf-8"
    )
    (directory / "auto_doctor.md").write_text("# session", encoding="utf-8")
    if qwen:
        (directory / "qwen_analysis.md").write_text("## Qwen", encoding="utf-8")
    return directory


def test_discover_auto_doctor_sessions_sorts_newest_first_and_detects_qwen(tmp_path):
    root = tmp_path / "reports" / "AutoDoctor"
    older = _report("2026-12-05T18:00:00+03:00", gpu_temp_avg=55, gpu_temp_max=70, ram_avg=40)
    newer = _report("2026-12-06T18:00:00+03:00", gpu_temp_avg=60, gpu_temp_max=75, ram_avg=50)
    _write_session(root, "2026-12-05_18-00-00", older)
    newer_dir = _write_session(root, "2026-12-06_18-00-00", newer, qwen=True)
    (root / "broken" ).mkdir()
    (root / "broken" / "auto_doctor.json").write_text("{broken", encoding="utf-8")

    sessions = discover_auto_doctor_sessions(root)

    assert len(sessions) == 2
    assert sessions[0]["directory"] == newer_dir
    assert sessions[0]["qwen_markdown_path"].exists()
    assert "samples" not in sessions[0]["report"]
    assert sessions[1]["sample_count"] == 10
    assert sessions[1]["duration_seconds"] == 30


def test_load_auto_doctor_report_validates_report_shape(tmp_path):
    path = tmp_path / "auto_doctor.json"
    path.write_text(json.dumps({"analysis": {"samples": 3}}), encoding="utf-8")
    assert load_auto_doctor_report(path)["analysis"]["samples"] == 3


def test_compare_auto_doctor_reports_calculates_newer_minus_older_delta():
    older = _report("2026-12-05T18:00:00+03:00", gpu_temp_avg=55, gpu_temp_max=70, ram_avg=40)
    newer = _report("2026-12-06T18:00:00+03:00", gpu_temp_avg=60, gpu_temp_max=78, ram_avg=50)

    rows = compare_auto_doctor_reports(older, newer)
    gpu_avg = next(row for row in rows if row["label"] == "Температура GPU — средняя")
    gpu_max = next(row for row in rows if row["label"] == "Температура GPU — максимум")
    ram_avg = next(row for row in rows if row["label"] == "RAM — среднее использование")

    assert gpu_avg["older"] == 55
    assert gpu_avg["newer"] == 60
    assert gpu_avg["delta"] == 5
    assert gpu_max["delta"] == 8
    assert ram_avg["delta"] == 10


def test_session_trend_points_are_oldest_to_newest_and_skip_missing_values():
    older = _report("2026-12-05T18:00:00+03:00", gpu_temp_avg=55, gpu_temp_max=70, ram_avg=40)
    newer = _report("2026-12-06T18:00:00+03:00", gpu_temp_avg=60, gpu_temp_max=78, ram_avg=50)
    sessions = [
        {"report": newer, "created_at": newer["report_created_at"], "directory": "newer"},
        {"report": older, "created_at": older["report_created_at"], "directory": "older"},
    ]

    points = build_session_trend_samples(sessions, "gpu_temperature_c", "max")

    assert [point["value"] for point in points] == [70, 78]
    assert points[0]["timestamp"] < points[1]["timestamp"]


def test_session_trend_omits_metric_when_all_values_are_missing():
    report = _report("2026-12-06T18:00:00+03:00", gpu_temp_avg=55, gpu_temp_max=70, ram_avg=40)
    report["analysis"]["metrics"].pop("cpu_temperature_c", None)
    sessions = [{"report": report, "created_at": report["report_created_at"], "directory": "one"}]

    assert build_session_trend_samples(sessions, "cpu_temperature_c", "avg") == []
