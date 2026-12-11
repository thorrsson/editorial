from __future__ import annotations

import json

import pytest
from docx import Document

from editorial.agents.llm import ChatResult, LLMError
from editorial.agents.reader_fit import ReaderFit
from editorial.ingest.service import ingest_docx
from editorial.models import Run
from editorial.reader_fit import measure_reader_fit, reader_payload


@pytest.fixture
def reader_docx(tmp_path):
    doc = Document()
    doc.core_properties.title = "Reader Test"
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph(
        "Mira crossed on the dawn ferry. The water was flat. She counted the lighthouse "
        "flashes until the counting stopped calming her. " * 8
    )
    doc.add_heading("Chapter Two", level=1)
    doc.add_paragraph(
        "The office smelled of toner. Mira read the ledger aloud. One of the names was hers. " * 8
    )
    doc.add_heading("Chapter Three", level=1)
    doc.add_paragraph("She crossed again in the dark.")
    path = tmp_path / "reader.docx"
    doc.save(path)
    return path


def _book(store, docx, book_id="reader"):
    ingest_docx(store, docx, book_id=book_id)
    book = store.get_book(book_id)
    book.audience = "literary fiction readers"
    store.save_book(book)
    return book


def _upload(client, docx_path, book_id="reader"):
    with open(docx_path, "rb") as f:
        return client.post(
            "/api/books",
            files={
                "file": (
                    "reader.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": book_id},
        )


def test_stub_reader_scores_each_chapter(store, reader_docx):
    _book(store, reader_docx)
    run = measure_reader_fit(store, "reader")

    assert store.get_book("reader").reader_generation == run.id
    payload = reader_payload(store, "reader")
    assert payload["counts"]["chapters"] == 3
    assert payload["averages"]["clarity"] >= 1
    assert run.status == "done"
    assert "engagement" in run.notes

    short = next(f for f in payload["fits"] if f["chapter_seq"] == 3)
    assert short["engagement"] == 2
    assert any(p["kind"] == "stop" for p in short["points"])


def test_reader_scores_are_clamped(store, reader_docx):
    _book(store, reader_docx)

    class FakeLLM:
        default_model = "fake-1"

        def chat(self, **kw) -> ChatResult:
            reply = {
                "engagement": 9,
                "clarity": -1,
                "tension": 4,
                "emotional_impact": 3,
                "hook": 5,
                "summary": "ok",
                "confusion": [],
                "stop": [],
                "notes": "",
            }
            return ChatResult(text=json.dumps(reply), tokens_in=10, tokens_out=20)

    result = ReaderFit(FakeLLM()).measure(
        store.get_book("reader"),
        [p for p in store.list_paragraphs("reader") if p.kind == "body"][:1],
        "literary fiction readers",
    )
    assert result.draft.engagement == 5
    assert result.draft.clarity == 1


def test_reader_prompt_includes_audience(store, reader_docx):
    book = _book(store, reader_docx)
    paragraph = next(p for p in store.list_paragraphs("reader") if p.kind == "body")
    seen: dict = {}

    class FakeLLM:
        default_model = "fake-1"

        def chat(self, **kw) -> ChatResult:
            seen.update(kw)
            return ChatResult(
                text=json.dumps(
                    {
                        "engagement": 3,
                        "clarity": 3,
                        "tension": 3,
                        "emotional_impact": 3,
                        "hook": 3,
                        "summary": "",
                        "confusion": [],
                        "stop": [],
                        "notes": "",
                    }
                )
            )

    ReaderFit(FakeLLM()).measure(book, [paragraph], "literary fiction readers")
    assert "literary fiction readers" in seen["user"]


class FailingMeasurer:
    mode = "test"
    model = "fake"

    def measure(self, book, paragraphs, audience):
        raise LLMError("reader died", tokens_in=4, tokens_out=5)


def test_failed_reader_run_keeps_previous(store, reader_docx):
    _book(store, reader_docx)
    first = measure_reader_fit(store, "reader")
    before = reader_payload(store, "reader")

    with pytest.raises(LLMError):
        measure_reader_fit(store, "reader", measurer=FailingMeasurer())

    assert store.get_book("reader").reader_generation == first.id
    assert reader_payload(store, "reader")["counts"] == before["counts"]
    failed = next(r for r in store.list_runs("reader") if r.status == "failed")
    assert store.list_fits("reader", failed.id) == []


def test_reader_api(client, reader_docx, wait_for_run):
    assert _upload(client, reader_docx).status_code == 200
    r = client.post("/api/books/reader/reader", json={"live": False})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["stage"] == "reader"
    assert wait_for_run(client, run["id"])["run"]["status"] == "done"

    payload = client.get("/api/books/reader/reader").json()
    assert payload["counts"]["chapters"] == 3
    assert payload["fits"][0]["engagement"] >= 1
