from hardware_doctor.core.first_run import (
    extract_model_names,
    mark_setup_complete,
    model_is_installed,
    pull_progress_percent,
    should_show_setup_wizard,
)


def test_model_name_matching_handles_latest_tag():
    assert model_is_installed("nomic-embed-text", ("nomic-embed-text:latest",))
    assert model_is_installed("qwen3:8b", ("qwen3:8b",))
    assert not model_is_installed("qwen3:8b", ("qwen3:4b",))


def test_extract_model_names_ignores_invalid_entries():
    payload = {
        "models": [
            {"name": "qwen3:8b"},
            {"name": "nomic-embed-text:latest"},
            None,
            {"other": "invalid"},
        ]
    }
    assert extract_model_names(payload) == ("qwen3:8b", "nomic-embed-text:latest")


def test_pull_progress_percent():
    assert pull_progress_percent({"status": "success"}) == 100
    assert pull_progress_percent({"status": "downloading", "completed": 25, "total": 100}) == 25
    assert pull_progress_percent({"status": "downloading", "completed": 200, "total": 100}) == 100
    assert pull_progress_percent({"status": "waiting"}) == 0


def test_fresh_profile_shows_wizard(tmp_path):
    assert should_show_setup_wizard(tmp_path)


def test_existing_database_skips_wizard(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "hardware_doctor.sqlite3").write_bytes(b"existing")
    assert not should_show_setup_wizard(tmp_path)


def test_completion_marker_skips_wizard_and_records_ai_choice(tmp_path):
    marker = mark_setup_complete(ai_enabled=False, app_root=tmp_path)
    assert marker.is_file()
    assert not should_show_setup_wizard(tmp_path)
    content = marker.read_text(encoding="utf-8")
    assert '"ai_enabled": false' in content



def test_force_setup_can_reopen_wizard_for_existing_profile(tmp_path):
    data = tmp_path / "data"
    data.mkdir()
    (data / "hardware_doctor.sqlite3").write_bytes(b"existing")
    assert should_show_setup_wizard(tmp_path, force=True)
