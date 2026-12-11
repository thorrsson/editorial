from __future__ import annotations

import json

import pytest
from docx import Document

from editorial.agents.dev_edit import (
    CardDraft,
    CardResult,
    CardWriter,
    DevDraft,
    DevResult,
    QueryDraft,
    StubCardWriter,
    StubDevelopmentalEditor,
)
from editorial.agents.llm import ChatResult, LLMError
from editorial.develop import decide_query, develop_book, dev_payload
from editorial.ingest.service import ingest_docx


@pytest.fixture
def dev_docx(tmp_path):
    doc = Document()
    doc.core_properties.title = "Dev Test"
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph(
        "Mira crossed on the dawn ferry. The water was flat and the pier was empty. "
        "She counted the lighthouse flashes until the counting stopped calming her. "
        "A man waited at the end of the pier and did not turn around. She decided to "
        "speak to him before the whistle blew, and then the whistle blew. " * 4
    )
    doc.add_heading("Chapter Two", level=1)
    doc.add_paragraph(
        "The office smelled of toner. Mira found the ledger where she had left it and "
        "read the names aloud. Two hundred and six names, and one of them was hers. "
        "She sat down on the floor and did not get up for a long time. " * 4
    )
    doc.add_heading("Chapter Three", level=1)
    doc.add_paragraph("She crossed again in the dark.")
    path = tmp_path / "dev.docx"
    doc.save(path)
    return path


def _book(store, docx, book_id="dev"):
    ingest_docx(store, docx, book_id=book_id)
    return store.get_book(book_id)


def _upload(client, docx_path, book_id="dev"):
    with open(docx_path, "rb") as f:
        return client.post(
            "/api/books",
            files={
                "file": (
                    "dev.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": book_id},
        )


def test_stub_read_builds_cards_letter_and_queries(store, dev_docx):
    _book(store, dev_docx)
    run = develop_book(store, "dev")

    assert store.get_book("dev").dev_generation == run.id
    assert run.status == "done"

    payload = dev_payload(store, "dev")
    assert payload["counts"]["chapters"] == 3
    assert payload["letter"]["content"].startswith("### Editorial read")
    assert payload["counts"]["queries"] >= 1

    short = [q for q in payload["queries"] if q["chapter_seq"] == 3]
    assert short, "the 5-word chapter should be flagged"
    assert short[0]["severity"] == "high"
    assert short[0]["kind"] == "structure"

    cards = {c["chapter_seq"]: c for c in payload["cards"]}
    assert cards[1]["word_count"] > 100
    assert cards[3]["word_count"] < 20


def test_gate_a_accept_and_reject(store, dev_docx):
    _book(store, dev_docx)
    develop_book(store, "dev")
    query = dev_payload(store, "dev")["queries"][0]

    accepted = decide_query(store, query["id"], "accept")
    assert accepted.status == "accepted"
    rejected = decide_query(store, query["id"], "reject")
    assert rejected.status == "rejected"

    payload = dev_payload(store, "dev")
    assert payload["counts"]["rejected"] == 1


class FailingEditor:
    mode = "test"
    model = "fake"

    def review(self, book, cards, bible):
        raise LLMError("editor died", tokens_in=5, tokens_out=6)


def test_failed_read_keeps_previous_generation(store, dev_docx):
    _book(store, dev_docx)
    first = develop_book(store, "dev")
    before = dev_payload(store, "dev")

    with pytest.raises(LLMError):
        develop_book(store, "dev", editor=FailingEditor())

    assert store.get_book("dev").dev_generation == first.id
    assert dev_payload(store, "dev")["counts"] == before["counts"]

    failed = next(r for r in store.list_runs("dev") if r.status == "failed")
    # partial cards are kept so the same run can resume; they are unpublished
    assert store.get_letter("dev", failed.id) is None


class BadQueryEditor:
    mode = "test"
    model = "fake"

    def review(self, book, cards, bible):
        return DevResult(
            draft=DevDraft(
                letter="Letter.",
                queries=[
                    QueryDraft(
                        chapter_seq=99,
                        kind="weird",
                        severity="urgent",
                        issue="Something is off.",
                    )
                ],
            )
        )


def test_invalid_query_fields_are_coerced(store, dev_docx):
    _book(store, dev_docx)
    develop_book(store, "dev", editor=BadQueryEditor())
    query = dev_payload(store, "dev")["queries"][0]
    assert query["chapter_seq"] == 0
    assert query["kind"] == "structure"
    assert query["severity"] == "medium"


def test_card_writer_parses_the_model_card(store, dev_docx):
    book = _book(store, dev_docx)
    reply = {
        "summary": "Mira crosses and meets a stranger.",
        "pov": "Mira",
        "events": ["She takes the ferry"],
        "ending_hook": "The man will not turn.",
        "tension": 9,
        "notes": "",
    }

    class FakeLLM:
        default_model = "fake-1"

        def chat(self, **kw) -> ChatResult:
            return ChatResult(text=json.dumps(reply), tokens_in=10, tokens_out=20)

    result = CardWriter(FakeLLM()).write(book, 1, "Chapter One", "Some chapter text.", 4)
    assert result.draft.summary.startswith("Mira crosses")
    assert result.draft.tension == 5  # clamped
    assert result.tokens_in == 10


def test_card_writer_condenses_long_chapters(store, tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph(("Mira walked. " * 4000))
    path = tmp_path / "long.docx"
    doc.save(path)
    book = _book(store, path, book_id="long")

    class FakeLLM:
        default_model = "fake-1"
        calls = 0

        def chat(self, *, system, user, **kw) -> ChatResult:
            self.calls += 1
            if system.startswith("Summarize"):
                return ChatResult(text="Mira walks for a long time.", tokens_in=100, tokens_out=50)
            return ChatResult(
                text=json.dumps(
                    {
                        "summary": "Mira walks.",
                        "pov": "Mira",
                        "events": [],
                        "ending_hook": "",
                        "tension": 2,
                        "notes": "",
                    }
                ),
                tokens_in=100,
                tokens_out=50,
            )

    llm = FakeLLM()
    paragraphs = [p for p in store.list_paragraphs("long") if p.kind == "body"]
    text = "\n\n".join(p.text for p in paragraphs)
    result = CardWriter(llm).write(book, 1, "Chapter One", text, len(text.split()))
    assert llm.calls >= 3  # several partials + the final card
    assert result.draft.summary == "Mira walks."


def test_develop_api(client, dev_docx, wait_for_run):
    assert _upload(client, dev_docx).status_code == 200
    r = client.post("/api/books/dev/develop", json={"live": False})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["stage"] == "develop"

    assert wait_for_run(client, run["id"])["run"]["status"] == "done"
    payload = client.get("/api/books/dev/dev").json()
    assert payload["counts"]["chapters"] == 3
    assert payload["counts"]["queries"] >= 1

    query = payload["queries"][0]
    r = client.post(f"/api/dev/queries/{query['id']}/decision", json={"action": "accept"})
    assert r.status_code == 200
    assert r.json()["query"]["status"] == "accepted"


def test_develop_is_refused_while_a_run_is_active(client, dev_docx):
    import os

    from editorial.models import Run
    from editorial.storage import Store

    _upload(client, dev_docx)
    Store(os.environ["EDITORIAL_DB"]).save_run(Run(book_id="dev", status="running"))
    r = client.post("/api/books/dev/develop", json={"live": False})
    assert r.status_code == 409
