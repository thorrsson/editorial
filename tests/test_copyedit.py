from __future__ import annotations

import pytest
from docx import Document

from editorial.copyedit import copyedit_book, scan_paragraph
from editorial.export.accept import visible_paragraphs
from editorial.ingest.service import ingest_docx
from editorial.models import Edit
from editorial.pipeline import _resolve_export_conflicts, export_book


@pytest.fixture
def copy_docx(tmp_path):
    doc = Document()
    doc.core_properties.title = "Copy Test"
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("The  the door opened. She waited .")
    doc.add_paragraph("He said the the word, and it was alot of color.")
    doc.add_paragraph("What?! No!!!")
    doc.add_paragraph("Wait....")
    path = tmp_path / "copy.docx"
    doc.save(path)
    return path


def _book(store, docx, book_id="copy"):
    ingest_docx(
        store,
        docx,
        book_id=book_id,
        style_sheet="British spelling (-ise, -our, grey). Serial comma.",
    )
    return store.get_book(book_id)


def _upload(client, docx_path, book_id="copy"):
    with open(docx_path, "rb") as f:
        return client.post(
            "/api/books",
            files={
                "file": (
                    "copy.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": book_id},
        )


def test_scan_finds_mechanical_problems():
    findings = scan_paragraph(
        "The  door . It was alot of color.", "British spelling (-ise, -our)"
    )
    rules = {f.rule for f in findings}
    assert "double_space" in rules
    assert "space_before_punctuation" in rules
    assert "alot" in rules
    assert "spelling_variant" in rules
    assert any(f.replace == "colour" for f in findings)


def test_scan_repeated_words_and_punctuation():
    findings = scan_paragraph("He said the the word. What?! No!!! Wait....")
    rules = {f.rule for f in findings}
    assert "repeated_word" in rules
    assert "repeated_punctuation" in rules
    assert "ellipsis" in rules


def test_copy_run_creates_reviewable_edits(store, copy_docx):
    _book(store, copy_docx)
    run = copyedit_book(store, "copy")

    assert run.status == "done"
    assert run.edit_count > 0
    edits = store.list_edits(run_id=run.id)
    assert edits
    paragraphs = {p.id: p for p in store.list_paragraphs("copy")}
    for edit in edits:
        assert edit.category == "copy"
        assert paragraphs[edit.paragraph_id].text.count(edit.original) == 1
        assert edit.original != edit.replacement

    assert any("colour" in e.replacement for e in edits)


def test_second_copy_run_skips_pending_edits(store, copy_docx):
    _book(store, copy_docx)
    copyedit_book(store, "copy")
    second = copyedit_book(store, "copy")

    assert second.edit_count == 0
    assert "skipped" in second.notes


def test_export_prefers_line_edits_over_overlapping_copy(store, tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Mira had grey eyes.")
    path = tmp_path / "conflict.docx"
    doc.save(path)
    ingest_docx(store, path, book_id="conflict")
    paragraph = next(p for p in store.list_paragraphs("conflict") if p.kind == "body")
    start = paragraph.text.index("grey")

    line = Edit(
        run_id="r_line",
        book_id="conflict",
        paragraph_id=paragraph.id,
        char_start=start,
        char_end=start + 4,
        original="grey",
        replacement="green",
        category="line",
        status="accepted",
    )
    copy = Edit(
        run_id="r_copy",
        book_id="conflict",
        paragraph_id=paragraph.id,
        char_start=start,
        char_end=start + 4,
        original="grey",
        replacement="gray",
        category="copy",
        status="accepted",
    )
    store.save_edits([line, copy])

    kept = _resolve_export_conflicts(store.list_edits(book_id="conflict", status="accepted"))
    assert [e.category for e in kept] == ["line"]

    out = tmp_path / "conflict-out.docx"
    export_book(store, "conflict", out)
    assert "Mira had green eyes." in visible_paragraphs(out)


def test_copy_api(client, copy_docx, wait_for_run):
    assert _upload(client, copy_docx).status_code == 200
    r = client.post("/api/books/copy/copy", json={})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["stage"] == "copy"
    payload = wait_for_run(client, run["id"])
    assert payload["run"]["status"] == "done"
    assert payload["counts"]["proposed"] > 0

    edit = payload["items"][0]
    r = client.post(f"/api/edits/{edit['id']}/decision", json={"action": "accept"})
    assert r.status_code == 200
    assert r.json()["edit"]["status"] == "accepted"
