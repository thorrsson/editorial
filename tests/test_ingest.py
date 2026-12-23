from __future__ import annotations

from docx import Document

from editorial.ingest.service import ingest_docx


def test_ingest_structure(store, sample_docx):
    book, paras = ingest_docx(store, sample_docx, book_id="test")
    assert book.word_count > 10
    assert book.chapter_detection == "headings"

    headings = [p for p in paras if p.kind == "heading"]
    assert [h.text for h in headings] == ["Chapter One", "Chapter Two"]
    assert {p.chapter_seq for p in paras} == {1, 2}

    body = [p for p in paras if p.kind == "body"]
    assert len(body) == 3
    assert all(p.editable for p in body)
    # first body paragraph of each chapter starts at seq 0
    assert body[0].seq == 0 and body[2].seq == 0


def test_ids_are_stable_across_reupload(store, sample_docx):
    _, first = ingest_docx(store, sample_docx, book_id="test")
    _, second = ingest_docx(store, sample_docx, book_id="test")
    assert [p.id for p in first] == [p.id for p in second]
    assert second[0].revision == 2
    assert all(p.active for p in store.list_paragraphs("test"))


def test_duplicate_paragraphs_get_distinct_ids(store, tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Same words.")
    doc.add_paragraph("Same words.")
    path = tmp_path / "dupes.docx"
    doc.save(path)

    _, paras = ingest_docx(store, path, book_id="dupes")
    body = [p for p in paras if p.kind == "body"]
    assert body[0].text == body[1].text
    assert body[0].id != body[1].id


def test_structured_content_is_ingested_but_not_editable(store, docx_with_field):
    _, paras = ingest_docx(store, docx_with_field, book_id="field")
    fielded = [p for p in paras if "Ticket" in p.text]
    assert fielded, "field paragraph should still be ingested"
    assert fielded[0].editable is False
    assert "fldSimple" in fielded[0].edit_block_reason

    plain = [p for p in paras if "plain and editable" in p.text]
    assert plain and plain[0].editable


def test_heading_fallback_without_styles(store, tmp_path):
    doc = Document()
    doc.add_paragraph("CHAPTER ONE")
    doc.add_paragraph("It was raining.")
    doc.add_paragraph("CHAPTER TWO")
    doc.add_paragraph("It was still raining.")
    path = tmp_path / "plain.docx"
    doc.save(path)

    book, paras = ingest_docx(store, path, book_id="plain")
    assert book.chapter_detection == "fallback-heuristic"
    assert [p.text for p in paras if p.kind == "heading"] == ["CHAPTER ONE", "CHAPTER TWO"]
    assert any("heuristic" in w for w in book.warnings)


def test_no_structure_falls_back_to_single_chapter(store, tmp_path):
    doc = Document()
    doc.add_paragraph("It was raining and nothing else happened for some time.")
    path = tmp_path / "one.docx"
    doc.save(path)

    book, paras = ingest_docx(store, path, book_id="one")
    assert book.chapter_detection == "single-chapter"
    assert all(p.chapter_seq == 0 for p in paras)


def test_ingest_rejects_unsafe_book_id(store, sample_docx):
    import pytest

    from editorial.ingest.service import ingest_docx

    with pytest.raises(ValueError):
        ingest_docx(store, sample_docx, book_id="../evil")
    with pytest.raises(ValueError):
        ingest_docx(store, sample_docx, book_id="has space")
