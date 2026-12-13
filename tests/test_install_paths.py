import sys

from hardware_doctor.core.paths import get_app_root, get_database_path


def test_frozen_app_uses_local_appdata(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))

    root = get_app_root()

    assert root == tmp_path / "HardwareDoctor"
    assert root.is_dir()
    assert get_database_path() == root / "data" / "hardware_doctor.sqlite3"


def test_source_app_keeps_project_root(monkeypatch):
    monkeypatch.delattr(sys, "frozen", raising=False)
    root = get_app_root()
    assert root.name == "HardwareDoctor"
