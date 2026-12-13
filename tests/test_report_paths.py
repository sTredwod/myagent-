from datetime import datetime

import pytest

from hardware_doctor.core.paths import create_report_directory


def test_report_directories_are_grouped_by_type_and_timestamp(tmp_path):
    stamp = datetime.fromisoformat("2026-12-06T14:38:22+03:00")
    first = create_report_directory("auto_doctor", stamp, app_root=tmp_path)
    second = create_report_directory("hardware_health", stamp, app_root=tmp_path)

    assert first.parent.name == "AutoDoctor"
    assert second.parent.name == "HardwareHealth"
    assert first.name == second.name == "2026-12-06_14-38-22"
    assert first.is_dir() and second.is_dir()


def test_report_directory_collision_gets_unique_suffix(tmp_path):
    stamp = datetime.fromisoformat("2026-12-06T14:38:22+03:00")
    first = create_report_directory("diagnostics", stamp, app_root=tmp_path)
    second = create_report_directory("diagnostics", stamp, app_root=tmp_path)

    assert first.name == "2026-12-06_14-38-22"
    assert second.name == "2026-12-06_14-38-22_02"


def test_unknown_report_category_is_rejected(tmp_path):
    with pytest.raises(ValueError):
        create_report_directory("unknown", app_root=tmp_path)
