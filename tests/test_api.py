from __future__ import annotations

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("EDITORIAL_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("EDITORIAL_UPLOADS", str(tmp_path / "uploads"))
    monkeypatch.setenv("EDITORIAL_EXPORTS", str(tmp_path / "exports"))
    from editorial.api.app import app

    with TestClient(app) as c:
        yield c


def _upload(client, docx_path, book_id="book"):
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
            data={"book_id": book_id, "author": "Test Author"},
        )


def test_ui_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "Editorial" in r.text


def test_full_review_flow(client, sample_docx, wait_for_run):
    r = _upload(client, sample_docx)
    assert r.status_code == 200, r.text
    book = r.json()["book"]
    assert book["id"] == "book"
    assert book["word_count"] > 0

    assert client.get("/api/books").json()["books"][0]["id"] == "book"

    r = client.post("/api/books/book/runs", json={"live": False})
    assert r.status_code == 200, r.text
    started = r.json()["run"]
    assert started["status"] in ("queued", "running", "done")

    payload = wait_for_run(client, started["id"])
    run = payload["run"]
    assert run["status"] == "done" and run["edit_count"] > 0
    assert payload["counts"]["proposed"] == run["edit_count"]
    item = payload["items"][0]
    assert item["diff"] and item["paragraph"]["text"]

    r = client.post(f"/api/edits/{item['id']}/decision", json={"action": "accept"})
    assert r.status_code == 200
    assert r.json()["edit"]["status"] == "accepted"

    r = client.post(f"/api/runs/{run['id']}/accept-all", json={})
    assert r.status_code == 200

    r = client.post("/api/books/book/export", json={})
    assert r.status_code == 200, r.text
    data = r.json()
    assert data["report"]["edits_applied"] > 0

    r = client.get(data["tracked"])
    assert r.status_code == 200
    assert r.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert len(r.content) > 1000

    r = client.get(data["clean"])
    assert r.status_code == 200


def test_export_without_decisions_is_rejected(client, sample_docx, wait_for_run):
    _upload(client, sample_docx)
    run = client.post("/api/books/book/runs", json={"live": False}).json()["run"]
    wait_for_run(client, run["id"])
    r = client.post("/api/books/book/export", json={})
    assert r.status_code == 400
    assert "no accepted edits" in r.json()["detail"]


def test_rejects_non_docx(client):
    r = client.post(
        "/api/books",
        files={"file": ("book.txt", b"hello", "text/plain")},
        data={"book_id": "book"},
    )
    assert r.status_code == 400


def test_run_reports_progress(client, sample_docx, wait_for_run):
    _upload(client, sample_docx)
    run = client.post("/api/books/book/runs", json={"live": False}).json()["run"]
    final = wait_for_run(client, run["id"])["run"]
    assert final["progress_total"] >= 1
    assert final["progress_done"] >= 1


def test_second_run_is_rejected_while_one_is_active(client, sample_docx):
    import os

    from editorial.models import Run
    from editorial.storage import Store

    _upload(client, sample_docx)
    Store(os.environ["EDITORIAL_DB"]).save_run(Run(book_id="book", status="running"))
    r = client.post("/api/books/book/runs", json={"live": False})
    assert r.status_code == 409
    assert "already running" in r.json()["detail"]


def test_interrupted_runs_are_failed_on_startup(client, sample_docx):
    import os

    from editorial.api.app import fail_stale_runs
    from editorial.models import Run
    from editorial.storage import Store

    _upload(client, sample_docx)
    store = Store(os.environ["EDITORIAL_DB"])
    store.save_run(Run(id="r_stale", book_id="book", status="running"))

    assert fail_stale_runs() >= 1
    stale = store.get_run("r_stale")
    assert stale.status == "failed"
    assert "restarted" in stale.error


def test_books_response_identifies_the_database(client, sample_docx):
    _upload(client, sample_docx)
    data = client.get("/api/books").json()
    assert data["db"]["name"].endswith(".db")
    assert data["db"]["path"].startswith("/")


def test_unknown_run_404(client):
    assert client.get("/api/runs/r_nope").status_code == 404
    assert client.get("/api/runs/r_nope/status").status_code == 404
    assert client.get("/api/books/nope").status_code == 404


def test_export_download_rejects_traversal_and_unknown_suffix(client):
    for name in ("..%2Fsecret.docx", "evil.exe", "a..b.docx", "report.pdf", "x.md"):
        r = client.get(f"/api/exports/{name}")
        assert r.status_code == 404, name
