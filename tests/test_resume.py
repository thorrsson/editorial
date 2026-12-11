from __future__ import annotations

import pytest
from docx import Document

from editorial.agents.archivist import BiblePassResult, StubArchivist
from editorial.agents.dev_edit import StubCardWriter
from editorial.agents.llm import LLMError
from editorial.agents.reader_fit import StubReaderFit
from editorial.bible import build_bible, bible_payload
from editorial.develop import develop_book, dev_payload
from editorial.ingest.service import ingest_docx
from editorial.reader_fit import measure_reader_fit, reader_payload


def _docx(tmp_path):
    doc = Document()
    doc.core_properties.title = "Resume"
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Mira had grey eyes.")
    doc.add_heading("Chapter Two", level=1)
    doc.add_paragraph("Mira was thirty years old.")
    doc.add_heading("Chapter Three", level=1)
    doc.add_paragraph("Mira worked as a clerk.")
    path = tmp_path / "resume.docx"
    doc.save(path)
    return path


class FailingWriter(StubCardWriter):
    def write(self, book, chapter_seq, title, text, word_count):
        if chapter_seq == 2:
            raise LLMError("writer interrupted")
        return super().write(book, chapter_seq, title, text, word_count)


class CountingWriter(StubCardWriter):
    def __init__(self):
        self.seen: list[int] = []

    def write(self, book, chapter_seq, title, text, word_count):
        self.seen.append(chapter_seq)
        return super().write(book, chapter_seq, title, text, word_count)


class FailingArchivist(StubArchivist):
    def run(self, book, paragraphs, entities):
        if paragraphs and paragraphs[0].chapter_seq == 2:
            raise LLMError("archivist interrupted")
        return super().run(book, paragraphs, entities)


class CountingArchivist(StubArchivist):
    def __init__(self):
        self.seen: list[int] = []

    def run(self, book, paragraphs, entities):
        self.seen.append(paragraphs[0].chapter_seq)
        return super().run(book, paragraphs, entities)


class FailingMeasurer(StubReaderFit):
    def measure(self, book, paragraphs, audience):
        if paragraphs and paragraphs[0].chapter_seq == 2:
            raise LLMError("reader interrupted")
        return super().measure(book, paragraphs, audience)


class CountingMeasurer(StubReaderFit):
    def __init__(self):
        self.seen: list[int] = []

    def measure(self, book, paragraphs, audience):
        self.seen.append(paragraphs[0].chapter_seq)
        return super().measure(book, paragraphs, audience)


def test_develop_resumes_after_a_failure(store, tmp_path):
    ingest_docx(store, _docx(tmp_path), book_id="resume")
    with pytest.raises(LLMError):
        develop_book(store, "resume", writer=FailingWriter())
    first = store.list_runs("resume")[0]
    assert first.status == "failed"
    assert store.list_checkpoints(first.id, "develop") == {"1"}

    writer = CountingWriter()
    second = develop_book(store, "resume", writer=writer, run=first)
    assert second.status == "done"
    assert writer.seen == [2, 3]
    cards = [c for c in store.list_cards("resume", second.id) if c.chapter_seq == 1]
    assert len(cards) == 1
    assert dev_payload(store, "resume")["counts"]["chapters"] == 3


def test_bible_resumes_without_duplicate_claims(store, tmp_path):
    ingest_docx(store, _docx(tmp_path), book_id="resume")
    with pytest.raises(LLMError):
        build_bible(store, "resume", archivist=FailingArchivist())
    first = store.list_runs("resume")[0]
    assert first.status == "failed"
    assert store.list_checkpoints(first.id, "bible") == {"1"}

    archivist = CountingArchivist()
    second = build_bible(store, "resume", archivist=archivist, run=first)
    assert second.status == "done"
    assert archivist.seen == [2, 3]
    payload = bible_payload(store, "resume")
    assert payload["counts"]["claims"] == 3
    quotes = [c["quote"] for c in payload["claims"]]
    assert len(quotes) == len(set(quotes))


def test_reader_resumes_after_a_failure(store, tmp_path):
    ingest_docx(store, _docx(tmp_path), book_id="resume")
    with pytest.raises(LLMError):
        measure_reader_fit(store, "resume", measurer=FailingMeasurer())
    first = store.list_runs("resume")[0]
    assert first.status == "failed"
    assert store.list_checkpoints(first.id, "reader") == {"1"}

    measurer = CountingMeasurer()
    second = measure_reader_fit(store, "resume", measurer=measurer, run=first)
    assert second.status == "done"
    assert measurer.seen == [2, 3]
    assert reader_payload(store, "resume")["counts"]["chapters"] == 3
