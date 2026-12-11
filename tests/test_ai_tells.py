from __future__ import annotations

import pytest
from docx import Document

from editorial.ai_tells import ai_payload, analyze_ai_tells, score_paragraph
from editorial.ingest.service import ingest_docx


@pytest.fixture
def ai_docx(tmp_path):
    doc = Document()
    doc.core_properties.title = "AI Signals"
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("**Introduction**")
    doc.add_paragraph(
        "In today's fast-paced world, it is important to note that the ever-evolving "
        "landscape of publishing demands that we delve into the tapestry of reader "
        "expectations and unlock the seamless potential of every manuscript."
    )
    doc.add_paragraph(
        "Mira crossed the water before dawn. The ferry was late. She counted the gulls "
        "until the counting stopped helping."
    )
    path = tmp_path / "ai.docx"
    doc.save(path)
    return path


def _book(store, docx, book_id="ai"):
    ingest_docx(store, docx, book_id=book_id)
    return store.get_book(book_id)


def _upload(client, docx_path, book_id="ai"):
    with open(docx_path, "rb") as f:
        return client.post(
            "/api/books",
            files={
                "file": (
                    "ai.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": book_id},
        )


def test_score_flags_markdown_artifacts():
    score, categories, matches = score_paragraph("**Introduction**")
    assert score >= 25
    assert "formatting" in categories
    assert any("markdown bold" in m for m in matches)


def test_score_flags_stacked_stock_phrases():
    score, categories, _ = score_paragraph(
        "It is important to note that we must delve into the ever-evolving landscape."
    )
    assert score >= 25
    assert "stock_phrase" in categories


def test_clean_prose_is_not_flagged():
    score, categories, _ = score_paragraph(
        "Mira crossed the water before dawn. The ferry was late. She counted the gulls."
    )
    assert score < 25
    assert categories == []


def test_analysis_flags_only_the_ai_paragraph(store, ai_docx):
    _book(store, ai_docx)
    run = analyze_ai_tells(store, "ai")
    payload = ai_payload(store, "ai")

    assert run.status == "done"
    assert payload["counts"]["flagged"] >= 2
    assert payload["counts"]["examined"] == 3
    assert "not proof" in payload["disclaimer"]

    quotes = " ".join(s["quote"] for s in payload["signals"])
    assert "fast-paced" in quotes
    assert "Mira crossed" not in quotes


def test_ai_payload_reports_categories(store, ai_docx):
    _book(store, ai_docx)
    analyze_ai_tells(store, "ai")
    payload = ai_payload(store, "ai")
    assert "stock_phrase" in payload["categories"]
    assert "formatting" in payload["categories"]


def test_ai_api(client, ai_docx, wait_for_run):
    assert _upload(client, ai_docx).status_code == 200
    r = client.post("/api/books/ai/ai", json={})
    assert r.status_code == 200, r.text
    run = r.json()["run"]
    assert run["stage"] == "ai"
    assert wait_for_run(client, run["id"])["run"]["status"] == "done"

    payload = client.get("/api/books/ai/ai").json()
    assert payload["counts"]["flagged"] >= 2
    assert payload["disclaimer"]


def test_trailing_participle_clauses():
    score, categories, _ = score_paragraph(
        "The door opened, leaving everything changed. The light shifted, making the room smaller."
    )
    assert "trailing_participle" in categories
    assert score >= 25


def test_em_dash_density_is_a_weak_signal():
    score, categories, _ = score_paragraph(
        "The road — the river — the town — the whole valley — was quiet."
    )
    assert "em_dash_density" in categories
    assert score < 25  # a single stylistic habit should not flag on its own


def test_rhetorical_symmetry():
    _, categories, _ = score_paragraph(
        "It was not only a question of money, but also a question of trust."
    )
    assert "rhetorical_symmetry" in categories


def test_abstract_nominalized_density():
    _, categories, _ = score_paragraph(
        "The implementation of the evaluation of the organization's documentation requires "
        "consideration of the administration's interpretation."
    )
    assert "abstract_prose" in categories


def test_one_line_beat_after_a_long_paragraph():
    _, categories, _ = score_paragraph("Everything changed.", prev_text="word " * 90)
    assert "one_line_beat" in categories


def test_tidy_phrasing():
    _, categories, _ = score_paragraph(
        "She felt a wave of relief, a sense of the weight of it, and a palpable stillness."
    )
    assert "tidy_prose" in categories


def test_near_duplicate_paragraphs_are_flagged(store, tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    text = (
        "Ethan walked into the empty lobby and took a deep breath. "
        "The lights were bright and the floor was cold. He looked around for a sign."
    )
    doc.add_paragraph(text)
    doc.add_paragraph(text)
    path = tmp_path / "dupes.docx"
    doc.save(path)
    ingest_docx(store, path, book_id="dupes")

    analyze_ai_tells(store, "dupes")
    payload = ai_payload(store, "dupes")
    categories = {c for s in payload["signals"] for c in s["categories"]}
    assert "near_duplicate" in categories


def test_book_level_can_be_elevated_without_paragraph_flags(store, tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("She took a deep breath, and her heart raced.")
    doc.add_heading("Chapter Two", level=1)
    doc.add_paragraph("He stepped forward, his voice trembling.")
    path = tmp_path / "uniform.docx"
    doc.save(path)
    ingest_docx(store, path, book_id="uniform")

    analyze_ai_tells(store, "uniform")
    payload = ai_payload(store, "uniform")
    assert payload["signals"] == []  # each paragraph is below the threshold
    assert payload["book_level"] == "elevated"
    assert payload["counts"]["average_score"] >= 18
