from __future__ import annotations

from docx import Document

from editorial.bible import bible_payload, build_bible, resolve_claim
from editorial.continuity import check_continuity, continuity_payload, set_flag_status
from editorial.develop import decide_query, develop_book, dev_payload
from editorial.ingest.service import ingest_docx
from editorial.pipeline import run_line_edit


def _docx(path, chapter_one, chapter_two, chapter_three=None):
    doc = Document()
    doc.core_properties.title = "Revision Test"
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph(chapter_one)
    doc.add_heading("Chapter Two", level=1)
    doc.add_paragraph(chapter_two)
    if chapter_three:
        doc.add_heading("Chapter Three", level=1)
        doc.add_paragraph(chapter_three)
    doc.save(path)
    return path


def _upload(client, path, book_id):
    with open(path, "rb") as f:
        return client.post(
            "/api/books",
            files={
                "file": (
                    "book.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": book_id},
        )


CH1 = "Mira had grey eyes. Mira was thirty years old. She walked in order to reach the ferry."
CH2 = "Mira had green eyes. Mira worked as a clerk."


def test_revision_two_reports_what_changed(store, tmp_path):
    v1 = _docx(tmp_path / "v1.docx", CH1, CH2)
    ingest_docx(store, v1, book_id="rev")
    first = store.get_revision("rev", 1)
    assert first is not None
    assert first.added == 2 and first.words_before == 0

    v2 = _docx(
        tmp_path / "v2.docx",
        CH1 + " The wind rose.",
        "Mira had green eyes. Mira worked as a ferryman.",
        "She crossed again in the dark.",
    )
    ingest_docx(store, v2, book_id="rev")
    second = store.get_revision("rev", 2)

    assert second is not None
    assert second.word_count > second.words_before
    assert second.changed == 2
    assert second.added == 1
    assert second.removed == 0
    assert "Chapter Three" in second.chapters_added
    assert any(s.kind == "modified" for s in second.samples)
    assert any(s.kind == "added" for s in second.samples)
    assert len(store.list_revisions("rev")) == 2


def test_pending_edit_survives_a_revision(store, tmp_path):
    v1 = _docx(tmp_path / "v1.docx", CH1, CH2)
    ingest_docx(store, v1, book_id="rev")
    run_line_edit(store, "rev")
    pending = store.list_edits(book_id="rev", status="proposed")
    assert pending

    v2 = _docx(tmp_path / "v2.docx", CH1 + " The wind rose.", CH2)
    ingest_docx(store, v2, book_id="rev")

    revision = store.get_revision("rev", 2)
    assert revision.edits_reanchored >= 1
    still = store.list_edits(book_id="rev", status="proposed")
    assert still


def test_bible_carries_a_superseded_fact(store, tmp_path):
    path = _docx(tmp_path / "b.docx", CH1, CH2)
    ingest_docx(store, path, book_id="rev")
    build_bible(store, "rev")
    payload = bible_payload(store, "rev")
    grey = next(
        c for c in payload["claims"] if c["predicate"] == "eye_color" and c["value"] == "grey"
    )
    resolve_claim(store, grey["id"], "canonical")

    run = build_bible(store, "rev")
    rebuilt = bible_payload(store, "rev")

    assert rebuilt["counts"]["contradictions"] == 0
    green = next(
        c for c in rebuilt["claims"] if c["predicate"] == "eye_color" and c["value"] == "green"
    )
    assert green["status"] == "superseded"
    assert "carried forward" in run.notes


def test_dev_read_carries_accepted_queries(store, tmp_path):
    path = _docx(tmp_path / "d.docx", CH1 * 4, CH2 * 4)
    ingest_docx(store, path, book_id="rev")
    develop_book(store, "rev")
    first = dev_payload(store, "rev")["queries"]
    accepted = next(q for q in first if q["status"] == "proposed")
    decide_query(store, accepted["id"], "accept")

    run = develop_book(store, "rev")
    second = dev_payload(store, "rev")["queries"]
    carried = [q for q in second if q["status"] == "accepted"]
    assert carried
    assert "carried forward" in run.notes


def test_continuity_carries_a_dismissed_flag(store, tmp_path):
    path = _docx(tmp_path / "c.docx", CH1, CH2)
    ingest_docx(store, path, book_id="rev")
    build_bible(store, "rev")
    payload = bible_payload(store, "rev")
    grey = next(
        c for c in payload["claims"] if c["predicate"] == "eye_color" and c["value"] == "grey"
    )
    resolve_claim(store, grey["id"], "canonical")

    check_continuity(store, "rev")
    flag = continuity_payload(store, "rev")["flags"][0]
    set_flag_status(store, flag["id"], "dismiss")

    run = check_continuity(store, "rev")
    report = continuity_payload(store, "rev")
    assert report["counts"]["dismissed"] == 1
    assert report["counts"]["open"] == 0
    assert "carried forward" in run.notes


def test_revisions_api(client, tmp_path):
    v1 = _docx(tmp_path / "v1.docx", CH1, CH2)
    v2 = _docx(tmp_path / "v2.docx", CH1 + " The wind rose.", CH2, "A third chapter.")
    assert _upload(client, v1, "rev").status_code == 200
    assert _upload(client, v2, "rev").status_code == 200

    listing = client.get("/api/books/rev/revisions").json()
    assert listing["current"] == 2
    assert [r["number"] for r in listing["revisions"]] == [1, 2]
    assert listing["revisions"][1]["changed"] >= 1

    detail = client.get("/api/books/rev/revisions/2").json()["revision"]
    assert detail["samples"]
    assert client.get("/api/books/rev/revisions/99").status_code == 404


def test_published_generations_survive_an_ingest(store, tmp_path):
    v1 = _docx(tmp_path / "g1.docx", CH1, CH2)
    ingest_docx(store, v1, book_id="gen")
    build_bible(store, "gen")
    develop_book(store, "gen")
    first_bible = store.get_book("gen").bible_generation
    first_dev = store.get_book("gen").dev_generation

    v2 = _docx(tmp_path / "g2.docx", CH1 + " The wind rose.", CH2)
    ingest_docx(store, v2, book_id="gen")

    book = store.get_book("gen")
    assert book.bible_generation == first_bible
    assert book.dev_generation == first_dev
    assert store.get_revision("gen", 2) is not None


def test_dev_decisions_carry_across_a_reingest(store, tmp_path):
    v1 = _docx(tmp_path / "dc1.docx", CH1 * 4, CH2 * 4)
    ingest_docx(store, v1, book_id="carry")
    develop_book(store, "carry")
    query = next(q for q in dev_payload(store, "carry")["queries"] if q["status"] == "proposed")
    decide_query(store, query["id"], "accept")

    v2 = _docx(tmp_path / "dc2.docx", CH1 * 4, CH2 * 4, "A small new chapter.")
    ingest_docx(store, v2, book_id="carry")
    develop_book(store, "carry")

    statuses = [q["status"] for q in dev_payload(store, "carry")["queries"]]
    assert "accepted" in statuses


def test_run_records_the_revision_it_read(store, tmp_path):
    v1 = _docx(tmp_path / "r1.docx", CH1, CH2)
    ingest_docx(store, v1, book_id="revno")
    run = build_bible(store, "revno")
    assert run.revision == 1

    v2 = _docx(tmp_path / "r2.docx", CH1 + " More.", CH2)
    ingest_docx(store, v2, book_id="revno")
    run2 = build_bible(store, "revno")
    assert run2.revision == 2
