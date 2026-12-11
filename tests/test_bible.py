from __future__ import annotations

import json

import pytest
from docx import Document

from editorial.agents.archivist import (
    Archivist,
    BibleExtraction,
    BiblePassResult,
    ExtractedClaim,
    ExtractedEntity,
)
from editorial.agents.llm import ChatResult, LLMError, ModelTruncated
from editorial.bible import bible_payload, build_bible, resolve_claim
from editorial.ingest.service import ingest_docx


@pytest.fixture
def bible_docx(tmp_path):
    doc = Document()
    doc.core_properties.title = "Bible Test"
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Mira had grey eyes. Mira was thirty years old.")
    doc.add_heading("Chapter Two", level=1)
    doc.add_paragraph("Mira had green eyes. Mira worked as a clerk.")
    path = tmp_path / "bible.docx"
    doc.save(path)
    return path


def _book(store, docx, book_id="bible"):
    ingest_docx(store, docx, book_id=book_id)
    return store.get_book(book_id)


def _upload(client, docx_path, book_id="bible"):
    with open(docx_path, "rb") as f:
        return client.post(
            "/api/books",
            files={
                "file": (
                    "bible.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": book_id},
        )


class FakeArchivist:
    mode = "test"
    model = "fake"

    def __init__(self, entities: list[ExtractedEntity], claims: list[ExtractedClaim]):
        self.extraction = BibleExtraction(entities=entities, claims=claims)
        self.calls = 0

    def run(self, book, paragraphs, entities):
        self.calls += 1
        return BiblePassResult(extraction=self.extraction, mode="test", model="fake")


class FailingArchivist:
    mode = "test"
    model = "fake"

    def run(self, book, paragraphs, entities):
        raise LLMError("provider exploded", tokens_in=10, tokens_out=20)


def test_stub_build_creates_entities_and_flags_contradiction(store, bible_docx):
    _book(store, bible_docx)
    run = build_bible(store, "bible")

    book = store.get_book("bible")
    assert book.bible_generation == run.id
    assert run.status == "done"

    payload = bible_payload(store, "bible")
    assert payload["counts"]["entities"] == 1
    assert payload["counts"]["claims"] == 4
    assert payload["counts"]["contradictions"] == 1

    eye = next(d for d in payload["disputes"] if d["predicate"] == "eye_color")
    assert eye["entity"] == "Mira"
    assert {c["value"] for c in eye["claims"]} == {"grey", "green"}
    assert all(c["status"] == "disputed" for c in eye["claims"])
    # every claim points at a real paragraph and quotes it
    paragraphs = {p.id: p for p in store.list_paragraphs("bible")}
    for claim in payload["claims"]:
        assert claim["quote"] in paragraphs[claim["paragraph_id"]].text


def test_resolving_a_dispute_supersedes_the_other_value(store, bible_docx):
    _book(store, bible_docx)
    build_bible(store, "bible")
    eye = next(d for d in bible_payload(store, "bible")["disputes"] if d["predicate"] == "eye_color")
    chosen = next(c for c in eye["claims"] if c["value"] == "grey")

    resolve_claim(store, chosen["id"], "canonical")

    payload = bible_payload(store, "bible")
    assert payload["counts"]["contradictions"] == 0
    grey = next(c for c in payload["claims"] if c["id"] == chosen["id"])
    assert grey["status"] == "canonical"
    green = next(c for c in payload["claims"] if c["value"] == "green" and c["predicate"] == "eye_color")
    assert green["status"] == "superseded"


def test_discarding_a_dispute_restores_the_other_value(store, bible_docx):
    _book(store, bible_docx)
    build_bible(store, "bible")
    eye = next(d for d in bible_payload(store, "bible")["disputes"] if d["predicate"] == "eye_color")
    green = next(c for c in eye["claims"] if c["value"] == "green")

    resolve_claim(store, green["id"], "discard")

    payload = bible_payload(store, "bible")
    assert payload["counts"]["contradictions"] == 0
    grey = next(c for c in payload["claims"] if c["value"] == "grey" and c["predicate"] == "eye_color")
    assert grey["status"] == "canonical"


def test_alias_merge_and_claim_resolution(store, tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Mira Adeyemi had grey eyes and worked as a clerk.")
    path = tmp_path / "alias.docx"
    doc.save(path)
    ingest_docx(store, path, book_id="alias")

    archivist = FakeArchivist(
        entities=[
            ExtractedEntity(name="Mira", kind="character", aliases=["Mira Adeyemi"]),
            ExtractedEntity(name="Mira Adeyemi", kind="character", aliases=[]),
        ],
        claims=[
            ExtractedClaim(
                paragraph_id="",
                subject="Mira",
                predicate="eye_color",
                value="grey",
                quote="had grey eyes",
            ),
            ExtractedClaim(
                paragraph_id="",
                subject="Mira Adeyemi",
                predicate="occupation",
                value="clerk",
                quote="worked as a clerk",
            ),
        ],
    )
    build_bible(store, "alias", archivist=archivist)

    payload = bible_payload(store, "alias")
    assert payload["counts"]["entities"] == 1
    assert payload["counts"]["claims"] == 2
    assert {c["entity_id"] for c in payload["claims"]} == {payload["entities"][0]["id"]}
    assert payload["entities"][0]["name"] == "Mira"
    assert "Mira Adeyemi" in payload["entities"][0]["aliases"]


def test_invalid_claims_are_rejected_not_stored(store, tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Mira had grey eyes.")
    path = tmp_path / "invalid.docx"
    doc.save(path)
    ingest_docx(store, path, book_id="invalid")

    archivist = FakeArchivist(
        entities=[ExtractedEntity(name="Mira", kind="character")],
        claims=[
            ExtractedClaim(
                paragraph_id="",
                subject="Mira",
                predicate="mood",
                value="melancholy",
                quote="Mira had grey eyes.",
            ),
            ExtractedClaim(
                paragraph_id="",
                subject="Mira",
                predicate="eye_color",
                value="grey",
                quote="a sentence that is not present",
            ),
            ExtractedClaim(
                paragraph_id="",
                subject="Mira",
                predicate="eye_color",
                value="grey",
                quote="had grey eyes",
            ),
        ],
    )
    run = build_bible(store, "invalid", archivist=archivist)

    payload = bible_payload(store, "invalid")
    assert payload["counts"]["claims"] == 1
    assert "rejected" in run.notes
    assert "predicate not allowed" in run.notes


def test_failed_build_does_not_replace_the_published_bible(store, bible_docx):
    _book(store, bible_docx)
    first = build_bible(store, "bible")
    before = bible_payload(store, "bible")

    with pytest.raises(LLMError):
        build_bible(store, "bible", archivist=FailingArchivist())

    after = bible_payload(store, "bible")
    assert store.get_book("bible").bible_generation == first.id
    assert after["counts"] == before["counts"]

    failed = next(r for r in store.list_runs("bible") if r.status == "failed")
    assert failed.stage == "bible"
    assert store.list_claims("bible", failed.id) == []  # partial generation removed


def test_rebuild_publishes_a_new_generation_and_keeps_history(store, bible_docx):
    _book(store, bible_docx)
    first = build_bible(store, "bible")
    second = build_bible(store, "bible")

    assert second.id != first.id
    assert store.get_book("bible").bible_generation == second.id
    assert bible_payload(store, "bible")["generation"] == second.id
    assert store.list_claims("bible", first.id)  # old snapshot retained


def test_archivist_parses_model_output(store, bible_docx):
    book = _book(store, bible_docx)
    paragraphs = [p for p in store.list_paragraphs("bible") if p.kind == "body"][:1]
    reply = {
        "entities": [{"name": "Mira", "kind": "character", "aliases": []}],
        "claims": [
            {
                "paragraph_id": paragraphs[0].id,
                "subject": "Mira",
                "predicate": "eye_color",
                "value": "grey",
                "quote": "grey eyes",
                "confidence": 0.9,
            }
        ],
        "notes": "",
    }

    class FakeLLM:
        default_model = "fake-1"

        def __init__(self):
            self.calls = 0

        def chat(self, **kw) -> ChatResult:
            self.calls += 1
            return ChatResult(text=json.dumps(reply), tokens_in=10, tokens_out=20)

    llm = FakeLLM()
    result = Archivist(llm).run(book, paragraphs, [])

    assert llm.calls == 1
    assert result.tokens_in == 10 and result.tokens_out == 20
    assert result.extraction.claims[0].value == "grey"


def test_archivist_halves_a_truncated_batch(store, tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Mira had grey eyes.")
    doc.add_paragraph("Mira was thirty years old.")
    path = tmp_path / "split.docx"
    doc.save(path)
    book = _book(store, path, book_id="split")
    paragraphs = [p for p in store.list_paragraphs("split") if p.kind == "body"][:2]
    payload = {
        "entities": [],
        "claims": [],
        "notes": "",
    }

    class ScriptedLLM:
        default_model = "fake-1"

        def __init__(self):
            self.replies = [ModelTruncated("too much", tokens_out=4000), None, None]

        def chat(self, **kw) -> ChatResult:
            reply = self.replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return ChatResult(text=json.dumps(payload), tokens_in=5, tokens_out=5)

    result = Archivist(ScriptedLLM(), max_tokens=8000).run(book, paragraphs, [])
    assert result.tokens_out == 4010
    assert result.extraction.claims == []


def test_bible_api_build_and_resolve(client, bible_docx, wait_for_run):
    assert _upload(client, bible_docx).status_code == 200

    r = client.post("/api/books/bible/bible", json={"live": False})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["stage"] == "bible"

    final = wait_for_run(client, run["id"])["run"]
    assert final["status"] == "done"

    payload = client.get("/api/books/bible/bible").json()
    assert payload["counts"]["contradictions"] == 1

    claim = payload["disputes"][0]["claims"][0]
    r = client.post(f"/api/claims/{claim['id']}/resolve", json={"action": "canonical"})
    assert r.status_code == 200

    assert client.get("/api/books/bible/bible").json()["counts"]["contradictions"] == 0


def test_bible_build_is_refused_while_a_run_is_active(client, bible_docx):
    import os

    from editorial.models import Run
    from editorial.storage import Store

    _upload(client, bible_docx)
    Store(os.environ["EDITORIAL_DB"]).save_run(Run(book_id="bible", status="running"))
    r = client.post("/api/books/bible/bible", json={"live": False})
    assert r.status_code == 409
