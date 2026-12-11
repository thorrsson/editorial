from __future__ import annotations

import os

import pytest
from docx import Document
from fastapi.testclient import TestClient

from editorial import auth


@pytest.fixture
def auth_client(tmp_path, monkeypatch):
    monkeypatch.setenv("EDITORIAL_AUTH", "required")
    monkeypatch.setenv("EDITORIAL_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("EDITORIAL_USERS", str(tmp_path / "cfg" / "users.json"))
    monkeypatch.setenv("EDITORIAL_DB", str(tmp_path / "auth.db"))
    monkeypatch.setenv("EDITORIAL_UPLOADS", str(tmp_path / "uploads"))
    monkeypatch.setenv("EDITORIAL_EXPORTS", str(tmp_path / "exports"))

    from editorial.api.app import app

    with TestClient(app) as client:
        yield client


def _token(email: str, role: str):
    _user, token = auth.create_user(email, role)
    return {"Authorization": f"Bearer {token}"}


def _upload(client, headers, tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Mira had grey eyes. She waited in order to leave.")
    path = tmp_path / "auth.docx"
    doc.save(path)
    with open(path, "rb") as f:
        return client.post(
            "/api/books",
            headers=headers,
            files={
                "file": (
                    "auth.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": "auth"},
        )


def test_health_is_public(auth_client):
    assert auth_client.get("/health").status_code == 200


def test_missing_token_is_rejected(auth_client):
    r = auth_client.get("/api/books")
    assert r.status_code == 401
    assert r.headers["www-authenticate"] == "Bearer"


def test_viewer_is_read_only(auth_client, tmp_path):
    headers = _token("viewer@example.com", "viewer")
    assert auth_client.get("/api/books", headers=headers).status_code == 200
    assert auth_client.post("/api/books/auth/runs", headers=headers, json={"live": False}).status_code == 403


def test_editor_can_run_but_not_change_settings(auth_client, tmp_path):
    headers = _token("editor@example.com", "editor")
    assert _upload(auth_client, headers, tmp_path).status_code == 200
    r = auth_client.post("/api/books/auth/runs", headers=headers, json={"live": False})
    assert r.status_code == 200, r.text
    assert r.json()["run"]["status"] in ("queued", "running", "done")

    assert auth_client.put(
        "/api/settings", headers=headers, json={"model": "x"}
    ).status_code == 403


def test_admin_can_change_settings(auth_client):
    headers = _token("admin@example.com", "admin")
    r = auth_client.put(
        "/api/settings",
        headers=headers,
        json={"base_url": "https://example.com/v1", "model": "m", "api_key": "k"},
    )
    assert r.status_code == 200
    assert auth_client.get("/api/auth/me", headers=headers).json()["user"]["role"] == "admin"


def test_invalid_token_is_rejected(auth_client):
    r = auth_client.get("/api/books", headers={"Authorization": "Bearer nope"})
    assert r.status_code == 401


def test_admin_manages_users(auth_client):
    admin = _token("admin-users@example.com", "admin")
    r = auth_client.post(
        "/api/users",
        headers=admin,
        json={"email": "new-user@example.com", "role": "viewer"},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["token"].startswith("edt_")
    assert "token_hash" not in body["user"]

    users = auth_client.get("/api/users", headers=admin).json()["users"]
    assert any(u["email"] == "new-user@example.com" for u in users)

    new_headers = {"Authorization": f"Bearer {body['token']}"}
    assert auth_client.get("/api/books", headers=new_headers).status_code == 200

    assert auth_client.delete("/api/users/new-user@example.com", headers=admin).status_code == 200
    assert auth_client.get("/api/books", headers=new_headers).status_code == 401

    editor = _token("editor-users@example.com", "editor")
    assert auth_client.get("/api/users", headers=editor).status_code == 403
    assert auth_client.get("/api/users").status_code == 401
