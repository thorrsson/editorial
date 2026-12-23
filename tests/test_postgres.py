from __future__ import annotations

import os
import time

import pytest

from editorial.bible import bible_payload, build_bible
from editorial.ingest.service import ingest_docx
from editorial.pipeline import run_line_edit
from editorial.storage import Store

DSN = os.environ.get("EDITORIAL_TEST_POSTGRES")
pytestmark = pytest.mark.skipif(not DSN, reason="set EDITORIAL_TEST_POSTGRES to run")


def test_postgres_pipeline(tmp_path):
    from docx import Document

    doc = Document()
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Mira had grey eyes. She waited in order to leave.")
    path = tmp_path / "pg.docx"
    doc.save(path)

    store = Store(DSN)
    book_id = f"pg-{time.time_ns()}"
    book, paragraphs = ingest_docx(store, path, book_id=book_id, style_sheet="British spelling")

    assert store.display_name
    assert book.word_count > 0
    run = run_line_edit(store, book_id)
    assert run.status == "done"
    assert run.edit_count > 0

    build_bible(store, book_id)
    assert bible_payload(store, book_id)["counts"]["entities"] >= 1
    assert len(store.list_revisions(book_id)) == 1
