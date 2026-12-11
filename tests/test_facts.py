from __future__ import annotations

import json

import pytest
from docx import Document

from editorial.agents.facts import FactExtractor
from editorial.agents.llm import ChatResult, LLMError
from editorial.facts import extract_facts, facts_payload, update_fact
from editorial.ingest.service import ingest_docx


@pytest.fixture
def nonfiction_docx(tmp_path):
    doc = Document()
    doc.core_properties.title = "Salt Trade"
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph(
        "In 1742, the first tollhouse opened at Burnmouth. By 1800, more than 40,000 tons "
        "of salt passed through the harbour each year. The duty was 3 shillings per bushel."
    )
    doc.add_heading("Chapter Two", level=1)
    doc.add_paragraph(
        "Women carried the pans on their backs. A pan weighed about 20 kilograms. "
        "The 1833 Factory Act did not cover salt workers. In 1845, a report counted "
        "1,200 workers in the parish."
    )
    path = tmp_path / "facts.docx"
    doc.save(path)
    return path


def _book(store, docx, book_id="facts"):
    ingest_docx(store, docx, book_id=book_id)
    return store.get_book(book_id)


def _upload(client, docx_path, book_id="facts"):
    with open(docx_path, "rb") as f:
        return client.post(
            "/api/books",
            files={
                "file": (
                    "facts.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": book_id},
        )


def test_stub_extracts_checkable_claims(store, nonfiction_docx):
    _book(store, nonfiction_docx)
    run = extract_facts(store, "facts")
    payload = facts_payload(store, "facts")

    assert run.status == "done"
    assert payload["counts"]["claims"] >= 4
    assert payload["counts"]["unsupported"] == payload["counts"]["claims"]
    assert payload["counts"]["unsupported_rate"] == 1.0
    assert payload["by_kind"]

    paragraphs = {p.id: p for p in store.list_paragraphs("facts")}
    for claim in payload["claims"]:
        assert claim["quote"] in paragraphs[claim["paragraph_id"]].text
        assert claim["statement"]
        assert claim["kind"] in ("number", "date", "name", "quote", "causal", "other")


def test_support_requires_a_source(store, nonfiction_docx):
    _book(store, nonfiction_docx)
    extract_facts(store, "facts")
    claim = facts_payload(store, "facts")["claims"][0]

    with pytest.raises(ValueError):
        update_fact(store, claim["id"], "support", source="")

    updated = update_fact(
        store, claim["id"], "support", source="British Newspaper Archive, 12 March 1742"
    )
    assert updated.status == "supported"
    assert "British Newspaper" in updated.source
    payload = facts_payload(store, "facts")
    assert payload["counts"]["supported"] == 1


def test_sources_carry_across_a_rebuild(store, nonfiction_docx):
    _book(store, nonfiction_docx)
    extract_facts(store, "facts")
    claim = facts_payload(store, "facts")["claims"][0]
    update_fact(store, claim["id"], "support", source="Archive A")

    run = extract_facts(store, "facts")
    payload = facts_payload(store, "facts")
    supported = [c for c in payload["claims"] if c["status"] == "supported"]
    assert supported
    assert supported[0]["source"] == "Archive A"
    assert "carried forward" in run.notes


def test_disputed_claim(store, nonfiction_docx):
    _book(store, nonfiction_docx)
    extract_facts(store, "facts")
    claim = facts_payload(store, "facts")["claims"][0]
    updated = update_fact(store, claim["id"], "dispute", note="The date is 1743 in the source.")
    assert updated.status == "disputed"
    assert "1743" in updated.note


class FailingExtractor:
    mode = "test"
    model = "fake"

    def extract(self, book, paragraphs):
        raise LLMError("extractor died", tokens_in=2, tokens_out=3)


def test_failed_extraction_keeps_previous_ledger(store, nonfiction_docx):
    _book(store, nonfiction_docx)
    first = extract_facts(store, "facts")
    before = facts_payload(store, "facts")

    with pytest.raises(LLMError):
        extract_facts(store, "facts", extractor=FailingExtractor())

    assert store.get_book("facts").fact_generation == first.id
    assert facts_payload(store, "facts")["counts"] == before["counts"]
    failed = next(r for r in store.list_runs("facts") if r.status == "failed")
    assert store.list_facts("facts", failed.id) == []


def test_fact_extractor_parses_model_output(store, nonfiction_docx):
    book = _book(store, nonfiction_docx)
    paragraph = next(p for p in store.list_paragraphs("facts") if p.kind == "body")
    reply = {
        "claims": [
            {
                "quote": "In 1742, the first tollhouse opened at Burnmouth.",
                "statement": "The first tollhouse opened at Burnmouth in 1742.",
                "kind": "date",
                "confidence": 0.9,
            }
        ],
        "notes": "",
    }

    class FakeLLM:
        default_model = "fake-1"

        def chat(self, **kw) -> ChatResult:
            return ChatResult(text=json.dumps(reply), tokens_in=8, tokens_out=9)

    result = FactExtractor(FakeLLM()).extract(book, [paragraph])
    assert result.tokens_in == 8
    assert result.claims[0].kind == "date"


def test_facts_api_build_and_support(client, nonfiction_docx, wait_for_run):
    assert _upload(client, nonfiction_docx).status_code == 200
    r = client.post("/api/books/facts/facts", json={"live": False})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["stage"] == "facts"
    assert wait_for_run(client, run["id"])["run"]["status"] == "done"

    payload = client.get("/api/books/facts/facts").json()
    assert payload["counts"]["claims"] >= 4
    claim = payload["claims"][0]

    r = client.post(f"/api/facts/{claim['id']}", json={"action": "support", "source": "Archive B"})
    assert r.status_code == 200
    assert r.json()["claim"]["status"] == "supported"
    assert client.get("/api/books/facts/facts").json()["counts"]["supported"] == 1

    r = client.post(f"/api/facts/{claim['id']}", json={"action": "support", "source": ""})
    assert r.status_code == 400
