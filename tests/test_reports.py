from __future__ import annotations

import csv
import io

from docx import Document

from editorial.ai_tells import analyze_ai_tells
from editorial.bible import bible_payload, build_bible, resolve_claim
from editorial.continuity import check_continuity
from editorial.develop import develop_book
from editorial.export.reports import render_docx, render_facts_csv, render_markdown
from editorial.facts import extract_facts
from editorial.ingest.service import ingest_docx
from editorial.reader_fit import measure_reader_fit


def _fixture(store, tmp_path):
    doc = Document()
    doc.core_properties.title = "Report Test"
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Mira had grey eyes. In 1742, the tollhouse opened. **Introduction**")
    doc.add_heading("Chapter Two", level=1)
    doc.add_paragraph(
        "Mira had green eyes. It is important to note that we must delve into the "
        "ever-evolving landscape. In 1845, 1,200 workers were counted."
    )
    path = tmp_path / "report.docx"
    doc.save(path)
    ingest_docx(store, path, book_id="report")

    build_bible(store, "report")
    payload = bible_payload(store, "report")
    grey = next(c for c in payload["claims"] if c["predicate"] == "eye_color" and c["value"] == "grey")
    resolve_claim(store, grey["id"], "canonical")
    develop_book(store, "report")
    check_continuity(store, "report")
    measure_reader_fit(store, "report")
    extract_facts(store, "report")
    analyze_ai_tells(store, "report")
    return store.get_book("report")


def _upload(client, tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Mira had grey eyes. In 1742, the tollhouse opened.")
    path = tmp_path / "api-report.docx"
    doc.save(path)
    with open(path, "rb") as f:
        return client.post(
            "/api/books",
            files={
                "file": (
                    "api-report.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": "report"},
        )


def test_markdown_report_has_every_section(store, tmp_path):
    book = _fixture(store, tmp_path)
    md = render_markdown(store, "report")

    assert md.startswith("# Editorial report")
    assert book.title in md
    for heading in (
        "## Revisions",
        "## Developmental read",
        "## Story bible",
        "## Continuity",
        "## Reader fit",
        "## Fact claims",
        "## AI-writing signals",
    ):
        assert heading in md
    assert "Signals, not proof" in md
    assert "1742" in md
    assert "bible 'grey'" in md


def test_docx_report_opens_and_contains_sections(store, tmp_path):
    _fixture(store, tmp_path)
    out = tmp_path / "report.docx"
    render_docx(store, "report", out)

    doc = Document(str(out))
    text = "\n".join(p.text for p in doc.paragraphs)
    for heading in ("Editorial report", "Story bible", "Reader fit", "Fact claims", "AI-writing signals"):
        assert heading in text
    assert doc.tables  # reader/facts tables exist


def test_facts_csv(store, tmp_path):
    _fixture(store, tmp_path)
    text = render_facts_csv(store, "report")
    rows = list(csv.reader(io.StringIO(text)))
    assert rows[0][:3] == ["id", "status", "kind"]
    assert any("1742" in " ".join(row) for row in rows[1:])
    assert any(row[1] == "unsupported" for row in rows[1:])


def test_report_api_all_formats(client, tmp_path):
    import os

    from editorial.facts import extract_facts
    from editorial.storage import Store

    assert _upload(client, tmp_path).status_code == 200
    extract_facts(Store(os.environ["EDITORIAL_DB"]), "report")

    for fmt, media in (
        ("md", "text/markdown"),
        ("docx", "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
        ("csv", "text/csv"),
    ):
        r = client.post("/api/books/report/report", json={"format": fmt})
        assert r.status_code == 200, r.text
        url = r.json()["url"]
        download = client.get(url)
        assert download.status_code == 200
        assert download.headers["content-type"].startswith(media)
        assert len(download.content) > 100


def test_report_rejects_unknown_format(client, tmp_path):
    assert _upload(client, tmp_path).status_code == 200
    r = client.post("/api/books/report/report", json={"format": "pdf"})
    assert r.status_code == 400
