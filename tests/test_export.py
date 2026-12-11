from __future__ import annotations

import zipfile
from collections import defaultdict

import pytest
from docx import Document

from editorial.edits import apply_edits
from editorial.export.accept import visible_paragraphs
from editorial.export.tracked_changes import AnchorMismatch
from editorial.ingest.service import ingest_docx
from editorial.pipeline import decide, export_book, run_line_edit


def _accept_all(store, book_id: str) -> int:
    n = 0
    for e in store.list_edits(book_id=book_id, status="proposed"):
        decide(store, e.id, "accept")
        n += 1
    return n


def _expected_texts(store, book_id: str) -> list[str]:
    paras = store.list_paragraphs(book_id)
    accepted = store.list_edits(book_id=book_id, status="accepted")
    grouped = defaultdict(list)
    for e in accepted:
        grouped[e.paragraph_id].append(e)
    return [apply_edits(p.text, grouped.get(p.id, [])) for p in paras]


def test_export_produces_real_tracked_changes(store, sample_docx, tmp_path):
    before = sample_docx.read_bytes()
    ingest_docx(store, sample_docx, book_id="t")
    run = run_line_edit(store, "t")
    assert run.edit_count >= 3

    accepted = _accept_all(store, "t")
    out = tmp_path / "tracked.docx"
    report, clean = export_book(store, "t", out)

    assert report.edits_applied == accepted
    assert clean is not None and clean.exists()

    xml = zipfile.ZipFile(out).read("word/document.xml").decode("utf-8")
    assert "<w:ins " in xml and "<w:del " in xml
    assert "<w:delText" in xml

    # simulate "accept all" in Word and compare with the expected edited text
    expected = _expected_texts(store, "t")
    assert visible_paragraphs(out, "accept") == expected
    assert visible_paragraphs(clean, "accept") == expected

    # the source file is never modified
    assert sample_docx.read_bytes() == before


def test_export_preserves_italics_inside_edited_text(store, sample_docx, tmp_path):
    ingest_docx(store, sample_docx, book_id="t")
    run_line_edit(store, "t")
    _accept_all(store, "t")
    out = tmp_path / "tracked.docx"
    export_book(store, "t", out)

    doc = Document(str(out))
    idx = next(
        i for i, p in enumerate(visible_paragraphs(out, "accept")) if p.startswith("She walked.")
    )
    paragraph = doc.paragraphs[idx]
    assert any(r.italic for r in paragraph.runs), "italic formatting was lost on edit"


def test_export_refuses_when_text_moved(store, sample_docx, tmp_path):
    ingest_docx(store, sample_docx, book_id="t")
    run_line_edit(store, "t")
    _accept_all(store, "t")

    doc = Document(str(sample_docx))
    doc.paragraphs[1].text = "Completely different text now."
    doc.save(str(sample_docx))

    with pytest.raises(AnchorMismatch):
        export_book(store, "t", tmp_path / "boom.docx")


def test_unchanged_edits_survive_reupload(store, sample_docx, tmp_path):
    ingest_docx(store, sample_docx, book_id="t")
    run_line_edit(store, "t")
    target_para = next(p for p in store.list_paragraphs("t") if "road was very long" in p.text)
    edits = store.list_edits(book_id="t", status="proposed")
    target = next(
        e for e in edits if e.paragraph_id == target_para.id and e.original.strip() == "very"
    )

    revised = Document(str(sample_docx))
    revised.paragraphs[2].text = "She walked. The road was very long. It had rained all morning."
    revised_path = tmp_path / "revised.docx"
    revised.save(revised_path)

    ingest_docx(store, revised_path, book_id="t")
    moved = store.get_edit(target.id)
    new_para = next(p for p in store.list_paragraphs("t") if "It had rained" in p.text)
    assert moved is not None
    assert moved.paragraph_id == new_para.id
    assert moved.status == "proposed"


def test_heavily_rewritten_paragraph_marks_edit_stale(store, sample_docx, tmp_path):
    ingest_docx(store, sample_docx, book_id="t")
    run_line_edit(store, "t")
    edits = [
        e
        for e in store.list_edits(book_id="t", status="proposed")
        if "road" in next(p.text for p in store.list_paragraphs("t") if p.id == e.paragraph_id)
    ]
    assert edits

    revised = Document(str(sample_docx))
    revised.paragraphs[2].text = "A bus arrived. Nothing whatsoever about a road remained."
    revised_path = tmp_path / "revised.docx"
    revised.save(revised_path)
    ingest_docx(store, revised_path, book_id="t")

    assert all(store.get_edit(e.id).status == "stale" for e in edits)
