from __future__ import annotations

from editorial.edits import apply_edits, occurrences, resolve_proposals
from editorial.ingest.service import ingest_docx
from editorial.models import EditProposal, Paragraph


def _para(text: str, pid: str = "p_1", editable: bool = True) -> Paragraph:
    return Paragraph(
        id=pid,
        book_id="b",
        chapter_seq=1,
        chapter_title="One",
        seq=0,
        docx_index=0,
        text=text,
        editable=editable,
        edit_block_reason="" if editable else "paragraph contains <fldSimple>",
    )


def _resolve(text: str, proposals: list[EditProposal], **kw):
    return resolve_proposals(
        run_id="r", book_id="b", proposals=proposals, paragraphs=[_para(text)], **kw
    )


def test_exact_span_resolution():
    edits, rejected = _resolve(
        "abc def", [EditProposal(paragraph_id="p_1", find="def", replace="ghi")]
    )
    assert not rejected
    assert len(edits) == 1
    e = edits[0]
    assert (e.char_start, e.char_end) == (4, 7)
    assert e.original == "def"


def test_missing_text_is_rejected():
    edits, rejected = _resolve(
        "abc def", [EditProposal(paragraph_id="p_1", find="zzz", replace="x")]
    )
    assert not edits
    assert "not found" in rejected[0].reason


def test_ambiguous_text_is_rejected_not_guessed():
    edits, rejected = _resolve(
        "a a", [EditProposal(paragraph_id="p_1", find="a", replace="b")]
    )
    assert not edits
    assert "occurs 2 times" in rejected[0].reason


def test_no_op_is_rejected():
    edits, rejected = _resolve(
        "abc", [EditProposal(paragraph_id="p_1", find="abc", replace="abc")]
    )
    assert not edits
    assert "no-op" in rejected[0].reason


def test_overlapping_edits_keep_the_first():
    edits, rejected = _resolve(
        "abcdef",
        [
            EditProposal(paragraph_id="p_1", find="abc", replace="X"),
            EditProposal(paragraph_id="p_1", find="cde", replace="Y"),
        ],
    )
    assert [e.original for e in edits] == ["abc"]
    assert "overlaps" in rejected[0].reason


def test_from_model_overlap_keeps_earliest():
    edits, rejected = _resolve(
        "abcdefg",
        [
            EditProposal(paragraph_id="p_1", find="def", replace="X"),
            EditProposal(paragraph_id="p_1", find="abcd", replace="Y"),
        ],
    )
    assert [e.original for e in edits] == ["abcd"]
    assert "overlaps" in rejected[0].reason


def test_non_editable_paragraph_is_rejected():
    edits, rejected = resolve_proposals(
        run_id="r",
        book_id="b",
        proposals=[EditProposal(paragraph_id="p_1", find="abc", replace="x")],
        paragraphs=[_para("abc", editable=False)],
    )
    assert not edits
    assert "not editable" in rejected[0].reason


def test_unknown_paragraph_is_rejected():
    edits, rejected = resolve_proposals(
        run_id="r",
        book_id="b",
        proposals=[EditProposal(paragraph_id="p_missing", find="a", replace="b")],
        paragraphs=[_para("abc")],
    )
    assert not edits
    assert "unknown paragraph" in rejected[0].reason


def test_apply_edits_round_trip(store, sample_docx, ):
    _, paras = ingest_docx(store, sample_docx, book_id="apply")
    p = [x for x in paras if x.kind == "body"][0]
    edits, _ = resolve_proposals(
        run_id="r",
        book_id="apply",
        proposals=[
            EditProposal(paragraph_id=p.id, find="very tired", replace="exhausted"),
            EditProposal(paragraph_id=p.id, find="in order to", replace="to"),
        ],
        paragraphs=[p],
    )
    out = apply_edits(p.text, edits)
    assert "exhausted" in out
    assert "very tired" not in out
    assert "in order to" not in out


def test_occurrences():
    assert occurrences("aaa", "aa") == [0, 1]
    assert occurrences("abc", "z") == []
