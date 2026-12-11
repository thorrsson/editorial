from __future__ import annotations

import json
import stat

import pytest
from editorial import config
from editorial.agents.llm import LLMConfigError

ENV_KEYS = [
    "EDITORIAL_BASE_URL",
    "OPENAI_BASE_URL",
    "EDITORIAL_MODEL",
    "OPENAI_MODEL",
    "EDITORIAL_API_KEY",
    "OPENAI_API_KEY",
]


@pytest.fixture
def cfg_dir(tmp_path, monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EDITORIAL_CONFIG_DIR", str(tmp_path / "cfg"))
    return tmp_path / "cfg"


def test_saved_settings_resolve_and_are_owner_only(cfg_dir):
    config.update_settings(
        base_url="https://provider.example/v1",
        model="some-model",
        api_key="sk-abcdef123456",
        max_tokens=12000,
    )
    resolved = config.resolve()
    assert resolved.ready
    assert resolved.source == "saved"
    assert resolved.model == "some-model"
    assert resolved.max_tokens == 12000

    path = config.settings_path()
    assert path.exists()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    view = config.public_settings()
    assert "sk-abcdef123456" not in json.dumps(view)
    assert view["api_key_hint"] == "…3456"
    assert view["api_key_set"] is True


def test_blank_api_key_keeps_existing(cfg_dir):
    config.update_settings(base_url="https://x/v1", model="m", api_key="sk-keepme-1234")
    config.update_settings(base_url="https://x/v2", api_key="")
    resolved = config.resolve()
    assert resolved.api_key == "sk-keepme-1234"
    assert resolved.base_url == "https://x/v2"


def test_clear_key(cfg_dir):
    config.update_settings(base_url="https://x/v1", model="m", api_key="sk-1")
    assert config.resolve().ready
    config.update_settings(clear_api_key=True)
    resolved = config.resolve()
    assert not resolved.ready
    assert "API key" in resolved.missing


def test_environment_fallback(cfg_dir, monkeypatch):
    monkeypatch.setenv("EDITORIAL_BASE_URL", "https://env.example/v1")
    monkeypatch.setenv("EDITORIAL_MODEL", "env-model")
    monkeypatch.setenv("EDITORIAL_API_KEY", "sk-env")

    resolved = config.resolve()
    assert resolved.source == "env"
    assert resolved.ready
    assert resolved.model == "env-model"


def test_saved_values_override_environment(cfg_dir, monkeypatch):
    monkeypatch.setenv("EDITORIAL_BASE_URL", "https://env.example/v1")
    monkeypatch.setenv("EDITORIAL_MODEL", "env-model")
    monkeypatch.setenv("EDITORIAL_API_KEY", "sk-env")

    config.update_settings(base_url="https://saved.example/v1", model="saved-model", api_key="sk-saved-999")
    resolved = config.resolve()
    assert resolved.source == "saved"
    assert resolved.base_url == "https://saved.example/v1"
    assert resolved.model == "saved-model"


def test_build_client_without_config_raises(cfg_dir):
    with pytest.raises(LLMConfigError):
        config.build_client()


# --------------------------------------------------------------------------- API


def _upload(client, docx_path):
    with open(docx_path, "rb") as f:
        return client.post(
            "/api/books",
            files={
                "file": (
                    "book.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": "book"},
        )


def test_settings_api_round_trip_without_leaking_key(client):
    r = client.put(
        "/api/settings",
        json={
            "base_url": "https://provider.example/v1",
            "model": "some-model",
            "api_key": "sk-very-secret-9999",
            "max_tokens": 16000,
        },
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ready"] is True
    assert body["model"] == "some-model"
    assert body["max_tokens"] == 16000
    assert "sk-very-secret-9999" not in r.text
    assert body["api_key_hint"] == "…9999"

    again = client.get("/api/settings")
    assert again.status_code == 200
    assert "sk-very-secret-9999" not in again.text
    assert again.json()["api_key_set"] is True


def test_connection_check_reports_provider(client):
    client.put(
        "/api/settings",
        json={"base_url": "https://x/v1", "model": "m", "api_key": "sk-1"},
    )
    r = client.post("/api/settings/test", json={})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] is True
    assert body["model"] == "m"
    assert body["reply"] == "OK"


def test_connection_check_requires_config(client):
    r = client.post("/api/settings/test", json={})
    assert r.status_code == 400
    assert "Missing" in r.json()["detail"]


def test_book_setup_patch(client, sample_docx):
    assert _upload(client, sample_docx).status_code == 200
    r = client.patch(
        "/api/books/book",
        json={
            "title": "The Salt Road",
            "author": "Nadia Okonjo",
            "style_sheet": "British spelling. Serial comma.",
            "voice_samples": ["This is a voice.", "", "This is another voice."],
        },
    )
    assert r.status_code == 200
    book = r.json()["book"]
    assert book["author"] == "Nadia Okonjo"
    assert book["voice_samples"] == ["This is a voice.", "This is another voice."]
    assert book["style_sheet"].startswith("British")

    got = client.get("/api/books/book").json()["book"]
    assert got["style_sheet"] == book["style_sheet"]


def test_exports_are_listed(client, sample_docx, wait_for_run):
    _upload(client, sample_docx)
    run = client.post("/api/books/book/runs", json={"live": False}).json()["run"]
    wait_for_run(client, run["id"])
    client.post(f"/api/runs/{run['id']}/accept-all", json={})
    exported = client.post("/api/books/book/export", json={}).json()

    listing = client.get("/api/books/book/exports").json()["exports"]
    assert listing
    assert {"tracked", "clean"} <= {e["kind"] for e in listing}
    assert any(e["url"] == exported["tracked"] for e in listing)


def test_health_alias(client):
    assert client.get("/health").status_code == 200


def test_cross_origin_requests_are_refused(client):
    r = client.get("/api/settings", headers={"Origin": "http://evil.example"})
    assert r.status_code == 403

    allowed = client.get("/api/settings", headers={"Origin": "http://localhost:8000"})
    assert allowed.status_code == 200


def test_v1_paths_explain_they_are_not_a_provider(client):
    r = client.get("/v1/models")
    assert r.status_code == 404
    error = r.json()["error"]
    assert error["code"] == "not_a_model_provider"
    assert "DeepSeek" in error["message"]


def test_unmatched_requests_are_recorded_with_user_agent(client):
    client.get("/v1/models", headers={"User-Agent": "some-local-tool/1.0"})
    entries = client.get("/api/diagnostics/unmatched").json()["requests"]
    assert any(
        e["path"] == "/v1/models" and e["user_agent"] == "some-local-tool/1.0"
        for e in entries
    )


def test_provider_url_pointing_at_this_app_is_rejected(client):
    r = client.put(
        "/api/settings",
        json={"base_url": "http://127.0.0.1:80/v1", "model": "m", "api_key": "sk-1"},
    )
    assert r.status_code == 400
    assert "editorial app itself" in r.json()["detail"]


def test_live_run_rejects_a_self_referential_provider(client, sample_docx):
    config.update_settings(
        base_url="http://127.0.0.1:80/v1", model="m", api_key="sk-1"
    )
    _upload(client, sample_docx)
    r = client.post("/api/books/book/runs", json={"live": True})
    assert r.status_code == 400
    assert "editorial app itself" in r.json()["detail"]
