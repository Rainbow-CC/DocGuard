from pathlib import Path

from docguard.settings import PROJECT_ROOT, Settings


def test_settings_reads_runtime_paths_from_environment(monkeypatch, tmp_path: Path) -> None:
    monkeypatch.setenv("DOCGUARD_DATABASE_PATH", str(tmp_path / "tasks.sqlite3"))
    monkeypatch.setenv("DOCGUARD_RESULT_WRITE_ROOT", str(tmp_path / "results"))
    monkeypatch.setenv("DOCGUARD_UPLOAD_WRITE_ROOT", str(tmp_path / "uploads"))
    monkeypatch.setenv("DOCGUARD_SKILL_ROOT", str(tmp_path / "skills"))
    monkeypatch.setenv("DOCGUARD_SOFFICE", "custom-soffice")
    monkeypatch.setenv("DOCGUARD_ADK_MODEL", "deepseek/test")
    monkeypatch.setenv("DOCGUARD_ADK_TIMEOUT_SECONDS", "30")
    monkeypatch.setenv("DOCGUARD_ADK_SESSION_DB", "data/debug/sessions.db")
    monkeypatch.setenv("DOCGUARD_ADK_WEB_PORT", "8113")
    monkeypatch.chdir(tmp_path)

    settings = Settings.from_environment()

    assert settings.database_path == tmp_path / "tasks.sqlite3"
    assert settings.result_write_root == tmp_path / "results"
    assert settings.upload_write_root == tmp_path / "uploads"
    assert settings.skill_root == tmp_path / "skills"
    assert settings.soffice == "custom-soffice"
    assert settings.adk_model == "deepseek/test"
    assert settings.adk_timeout_seconds == 30
    assert settings.adk_session_db == PROJECT_ROOT / "data/debug/sessions.db"
    assert settings.adk_web_port == 8113
