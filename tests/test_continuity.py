from __future__ import annotations

import json

import pytest
from docx import Document

from editorial.agents.continuity import ContinuityChecker
from editorial.agents.llm import ChatResult, LLMError
from editorial.bible import bible_payload, build_bible, resolve_claim
from editorial.continuity import (
    check_continuity,
    check_edit_continuity,
    continuity_payload,
    set_flag_status,
)
from editorial.ingest.service import ingest_docx
from editorial.models import Edit


@pytest.fixture
def continuity_docx(tmp_path):
    doc = Document()
    doc.core_properties.title = "Continuity Test"
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Mira had grey eyes. Mira was thirty years old.")
    doc.add_heading("Chapter Two", level=1)
    doc.add_paragraph("Mira had green eyes. Mira worked as a clerk.")
    path = tmp_path / "continuity.docx"
    doc.save(path)
    return path


def _book(store, docx, book_id="cont"):
    ingest_docx(store, docx, book_id=book_id)
    return store.get_book(book_id)


def _upload(client, docx_path, book_id="cont"):
    with open(docx_path, "rb") as f:
        return client.post(
            "/api/books",
            files={
                "file": (
                    "cont.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": book_id},
        )


def _resolve_eyes_to_grey(store, book_id="cont"):
    payload = bible_payload(store, book_id)
    grey = next(
        c
        for c in payload["claims"]
        if c["predicate"] == "eye_color" and c["value"] == "grey"
    )
    resolve_claim(store, grey["id"], "canonical")


def test_disputed_attributes_are_not_flagged(store, continuity_docx):
    _book(store, continuity_docx)
    build_bible(store, "cont")

    # grey vs green is still disputed; there is no canonical eye colour yet
    run = check_continuity(store, "cont")
    flags = continuity_payload(store, "cont")["flags"]
    assert not [f for f in flags if f["predicate"] == "eye_color"]
    assert run.status == "done"


def test_canonical_claim_flags_the_contradiction(store, continuity_docx):
    _book(store, continuity_docx)
    build_bible(store, "cont")
    _resolve_eyes_to_grey(store)

    run = check_continuity(store, "cont")
    payload = continuity_payload(store, "cont")
    flags = payload["flags"]
    assert run.status == "done"
    eye = [f for f in flags if f["predicate"] == "eye_color"]
    assert len(eye) == 1
    flag = eye[0]
    assert flag["expected"] == "grey"
    assert flag["found"] == "green"
    assert flag["chapter_seq"] == 2
    assert "green eyes" in flag["quote"]
    assert payload["counts"]["open"] == len(flags)

    # age and occupation agree with the bible
    assert not [f for f in flags if f["predicate"] in ("age", "occupation")]


def test_flag_status_changes(store, continuity_docx):
    _book(store, continuity_docx)
    build_bible(store, "cont")
    _resolve_eyes_to_grey(store)
    check_continuity(store, "cont")
    flag = continuity_payload(store, "cont")["flags"][0]

    set_flag_status(store, flag["id"], "dismiss")
    payload = continuity_payload(store, "cont")
    assert payload["counts"]["dismissed"] == 1
    assert payload["counts"]["open"] == 0

    set_flag_status(store, flag["id"], "open")
    assert continuity_payload(store, "cont")["counts"]["open"] == 1


def test_proposed_edit_is_checked_before_acceptance(store, continuity_docx):
    _book(store, continuity_docx)
    build_bible(store, "cont")
    _resolve_eyes_to_grey(store)

    paragraph = next(p for p in store.list_paragraphs("cont") if "grey eyes" in p.text)
    start = paragraph.text.index("grey")
    edit = Edit(
        run_id="r_manual",
        book_id="cont",
        paragraph_id=paragraph.id,
        char_start=start,
        char_end=start + 4,
        original="grey",
        replacement="green",
        status="proposed",
    )
    store.save_edits([edit])

    flags = check_edit_continuity(store, edit.id)
    assert flags
    assert flags[0]["found"] == "green"
    assert flags[0]["expected"] == "grey"

    # an edit that does not touch a canonical fact raises nothing
    other = Edit(
        run_id="r_manual",
        book_id="cont",
        paragraph_id=paragraph.id,
        char_start=paragraph.text.index("."),
        char_end=paragraph.text.index(".") + 1,
        original=".",
        replacement=", and the wind rose.",
        status="proposed",
    )
    store.save_edits([other])
    assert check_edit_continuity(store, other.id) == []


class FailingChecker:
    mode = "test"
    model = "fake"

    def check(self, book, paragraphs, claims, entities):
        raise LLMError("checker died", tokens_in=3, tokens_out=4)


def test_failed_pass_keeps_previous_report(store, continuity_docx):
    _book(store, continuity_docx)
    build_bible(store, "cont")
    _resolve_eyes_to_grey(store)
    first = check_continuity(store, "cont")
    before = continuity_payload(store, "cont")

    with pytest.raises(LLMError):
        check_continuity(store, "cont", checker=FailingChecker())

    assert store.get_book("cont").continuity_generation == first.id
    assert continuity_payload(store, "cont")["counts"] == before["counts"]

    failed = next(r for r in store.list_runs("cont") if r.status == "failed")
    assert store.list_flags("cont", failed.id) == []


def test_llm_checker_parses_flags(store, continuity_docx):
    book = _book(store, continuity_docx)
    build_bible(store, "cont")
    _resolve_eyes_to_grey(store)
    claims = store.list_claims("cont", book.bible_generation, status="canonical")
    entities = store.list_entities("cont", book.bible_generation)
    paragraph = next(p for p in store.list_paragraphs("cont") if "green eyes" in p.text)

    reply = {
        "flags": [
            {
                "entity": "Mira",
                "predicate": "eye_color",
                "expected": "grey",
                "found": "green",
                "quote": "Mira had green eyes.",
                "paragraph_id": paragraph.id,
                "severity": "high",
                "note": "",
            }
        ],
        "notes": "",
    }

    class FakeLLM:
        default_model = "fake-1"

        def chat(self, **kw) -> ChatResult:
            return ChatResult(text=json.dumps(reply), tokens_in=7, tokens_out=9)

    result = ContinuityChecker(FakeLLM()).check(book, [paragraph], claims, entities)
    assert result.tokens_in == 7
    assert result.flags[0].found == "green"


def test_continuity_api_build_and_dismiss(client, continuity_docx, wait_for_run):
    assert _upload(client, continuity_docx).status_code == 200

    bible_run = client.post("/api/books/cont/bible", json={"live": False}).json()["run"]
    wait_for_run(client, bible_run["id"])

    payload = client.get("/api/books/cont/bible").json()
    grey = next(
        c for c in payload["claims"]
        if c["predicate"] == "eye_color" and c["value"] == "grey"
    )
    assert client.post(
        f"/api/claims/{grey['id']}/resolve", json={"action": "canonical"}
    ).status_code == 200

    r = client.post("/api/books/cont/continuity", json={"live": False})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["stage"] == "continuity"
    assert wait_for_run(client, run["id"])["run"]["status"] == "done"

    report = client.get("/api/books/cont/continuity").json()
    assert report["counts"]["flags"] >= 1
    flag = report["flags"][0]

    r = client.post(f"/api/continuity/flags/{flag['id']}/status", json={"action": "dismiss"})
    assert r.status_code == 200
    assert client.get("/api/books/cont/continuity").json()["counts"]["dismissed"] == 1
