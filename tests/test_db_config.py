from __future__ import annotations

import pytest

from editorial import config


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    for key in ("EDITORIAL_DB",):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EDITORIAL_CONFIG_DIR", str(tmp_path / "cfg"))
    return tmp_path / "cfg"


def test_database_url_is_saved_in_the_config_file(cfg_dir):
    config.update_settings(database_url="postgresql://user:secret@db.example:5432/editorial?sslmode=require")
    assert config.database_dsn().startswith("postgresql://user:secret@")
    assert config.database_source() == "config"

    info = config.database_info()
    assert info["name"] == "editorial"
    assert "secret" not in info["dsn"]
    assert "user:***@" in info["dsn"]
    assert info["source"] == "config"


def test_environment_overrides_the_config_file(cfg_dir, monkeypatch):
    config.update_settings(database_path=str(cfg_dir / "from-config.db"))
    assert config.database_source() == "config"
    monkeypatch.setenv("EDITORIAL_DB", "postgresql://env/db")
    assert config.database_dsn() == "postgresql://env/db"
    assert config.database_source() == "environment"


def test_sqlite_path_config(cfg_dir):
    config.update_settings(database_path=str(cfg_dir / "local.db"))
    assert config.database_dsn() == str(cfg_dir / "local.db")
    assert config.database_info()["name"] == "local.db"


def test_clear_database(cfg_dir):
    config.update_settings(database_url="postgresql://u:p@h/db")
    config.update_settings(clear_database=True)
    assert config.database_dsn() == "editorial.db"
    assert config.database_source() == "default"


def test_config_set_cli_writes_the_database(monkeypatch, cfg_dir):
    from editorial.cli import main

    path = cfg_dir / "cli.db"
    assert main(["config", "set", "--database-path", str(path)]) == 0
    assert config.database_dsn() == str(path)
