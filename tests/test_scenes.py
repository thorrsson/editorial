from __future__ import annotations

from docx import Document

from editorial.agents.line_edit import build_batches
from editorial.ingest.service import ingest_docx


def _docx(tmp_path):
    doc = Document()
    doc.core_properties.title = "Scenes"
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("First paragraph of the opening scene.")
    doc.add_paragraph("***")
    doc.add_paragraph("Second scene begins here.")
    doc.add_paragraph("It continues in the same scene.")
    doc.add_heading("Chapter Two", level=1)
    doc.add_paragraph("A new chapter, first scene.")
    doc.add_paragraph("---")
    doc.add_paragraph("A new scene after the break.")
    path = tmp_path / "scenes.docx"
    doc.save(path)
    return path


def test_ingest_assigns_scenes_and_breaks(store, tmp_path):
    _, paragraphs = ingest_docx(store, _docx(tmp_path), book_id="scenes")
    by_text = {p.text: p for p in paragraphs if p.kind == "body"}

    assert by_text["First paragraph of the opening scene."].scene_seq == 0
    assert by_text["***"].scene_seq == 0
    assert by_text["***"].editable is False
    assert by_text["***"].edit_block_reason == "scene break"
    assert by_text["Second scene begins here."].scene_seq == 1
    assert by_text["It continues in the same scene."].scene_seq == 1
    assert by_text["A new chapter, first scene."].scene_seq == 0
    assert by_text["---"].scene_seq == 0
    assert by_text["A new scene after the break."].scene_seq == 1

    scenes = store.list_scenes("scenes", 1)
    assert len(scenes) == 4
    assert [(s.chapter_seq, s.seq) for s in scenes] == [(1, 0), (1, 1), (2, 0), (2, 1)]
    assert all(s.word_count > 0 for s in scenes)
    assert scenes[0].start_paragraph_id == by_text["First paragraph of the opening scene."].id
    assert scenes[0].end_paragraph_id == by_text["First paragraph of the opening scene."].id


def test_batches_do_not_cross_scenes(store, tmp_path):
    _, paragraphs = ingest_docx(store, _docx(tmp_path), book_id="scenes")
    batches = build_batches(paragraphs, max_chars=10)
    for batch in batches:
        assert len({(p.chapter_seq, p.scene_seq) for p in batch.targets}) == 1


def test_scenes_api(client, tmp_path):
    with open(_docx(tmp_path), "rb") as f:
        r = client.post(
            "/api/books",
            files={
                "file": (
                    "scenes.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": "scenes"},
        )
    assert r.status_code == 200, r.text
    payload = client.get("/api/books/scenes/scenes").json()
    assert payload["revision"] == 1
    assert len(payload["scenes"]) == 4


def test_a_book_without_breaks_has_one_scene_per_chapter(store, sample_docx):
    _, paragraphs = ingest_docx(store, sample_docx, book_id="plain")
    scenes = store.list_scenes("plain", 1)
    assert len(scenes) == 2
    assert {s.chapter_seq for s in scenes} == {1, 2}
    assert all(s.seq == 0 for s in scenes)
