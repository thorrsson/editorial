from __future__ import annotations

import json

import pytest

from editorial.agents.line_edit import LineEditor, StubLineEditor, build_batches
from editorial.agents.llm import ChatResult, LLMError, ModelTruncated
from editorial.ingest.service import ingest_docx


class FakeLLM:
    name = "fake"
    default_model = "fake-1"

    def __init__(self, replies: list[str]):
        self.replies = list(replies)
        self.calls: list[dict] = []

    def chat(self, *, system, user, model=None, max_tokens=4096, temperature=0.2) -> ChatResult:
        self.calls.append({"system": system, "user": user, "model": model})
        return ChatResult(text=self.replies.pop(0), tokens_in=11, tokens_out=22)


def _edit_payload(paragraph_id: str, find: str, replace: str, **kw) -> dict:
    return {
        "paragraph_id": paragraph_id,
        "find": find,
        "replace": replace,
        "category": kw.get("category", "line"),
        "rationale": kw.get("rationale", "test"),
        "confidence": kw.get("confidence", 0.8),
    }


def test_agent_only_returns_target_paragraphs(store, sample_docx):
    book, paras = ingest_docx(store, sample_docx, book_id="t")
    body = [p for p in paras if p.kind == "body"]
    chapter_one, chapter_two = body[0], body[2]
    assert chapter_one.chapter_seq == 1 and chapter_two.chapter_seq == 2

    llm = FakeLLM(
        [
            json.dumps(
                {
                    "edits": [
                        _edit_payload(chapter_one.id, "very tired", "exhausted"),
                        _edit_payload(chapter_two.id, "utilize", "use"),
                    ],
                    "notes": "one note",
                }
            )
        ]
    )
    result = LineEditor(llm).run(book, paras, chapter_seq=1)

    assert [p.paragraph_id for p in result.proposals] == [chapter_one.id]
    assert result.tokens_in == 11 and result.tokens_out == 22
    # chapter two must not even be in the prompt
    assert "At this point in time" not in llm.calls[0]["user"]
    assert "<targets>" in llm.calls[0]["user"]


def test_agent_retries_on_unparseable_output(store, sample_docx):
    book, paras = ingest_docx(store, sample_docx, book_id="t")
    llm = FakeLLM(["I'm afraid I can't do that.", json.dumps({"edits": [], "notes": ""})])

    result = LineEditor(llm).run(book, paras, chapter_seq=1)

    assert result.proposals == []
    assert len(llm.calls) == 2
    assert "could not be parsed" in llm.calls[1]["user"].lower()


def test_prompt_includes_voice_samples_and_context(store, sample_docx):
    book, paras = ingest_docx(store, sample_docx, book_id="t")
    book.voice_samples = ["A sample of the author's own voice."]
    book.style_sheet = "British spelling."

    batches = build_batches([p for p in paras if p.chapter_seq == 1], max_chars=45)
    assert len(batches) >= 2
    second = batches[1]
    user = LineEditor(FakeLLM([]))._user_message(book, second, second.targets, [])

    assert "<voice_samples>" in user
    assert "British spelling." in user
    assert 'role="context"' in user
    assert "<style_sheet>" in user


def test_batches_do_not_cross_chapters(store, sample_docx):
    _, paras = ingest_docx(store, sample_docx, book_id="t")
    batches = build_batches(paras)
    for batch in batches:
        assert len({p.chapter_seq for p in batch.targets}) == 1


def test_stub_editor_produces_valid_non_overlapping_proposals(store, sample_docx):
    book, paras = ingest_docx(store, sample_docx, book_id="t")
    result = StubLineEditor().run(book, paras)
    assert result.proposals
    assert len(result.proposals) <= 2 * len([p for p in paras if p.kind == "body"])

    by_para = {}
    for prop in result.proposals:
        text = next(p.text for p in paras if p.id == prop.paragraph_id)
        assert text.count(prop.find) == 1
        assert prop.replace != prop.find
        span = (text.index(prop.find), text.index(prop.find) + len(prop.find))
        for other in by_para.setdefault(prop.paragraph_id, []):
            assert span[1] <= other[0] or span[0] >= other[1]
        by_para[prop.paragraph_id].append(span)


def test_stub_editor_respects_chapter_scope(store, sample_docx):
    book, paras = ingest_docx(store, sample_docx, book_id="t")
    result = StubLineEditor().run(book, paras, chapter_seq=2)
    assert result.proposals
    for prop in result.proposals:
        para = next(p for p in paras if p.id == prop.paragraph_id)
        assert para.chapter_seq == 2


class ScriptedLLM:
    """Returns a scripted sequence of ChatResults or raised exceptions."""

    default_model = "scripted-1"

    def __init__(self, script):
        self.script = list(script)
        self.calls: list[dict] = []

    def chat(self, **kw) -> ChatResult:
        self.calls.append(kw)
        if not self.script:
            return ChatResult(text='{"edits": [], "notes": ""}')
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


def _target_count(user: str) -> int:
    block = user.split("<targets>", 1)[1].split("</targets>", 1)[0]
    return block.count("<paragraph id=")


def test_truncation_splits_the_batch_in_half(store, sample_docx):
    book, paras = ingest_docx(store, sample_docx, book_id="t")
    llm = ScriptedLLM(
        [
            ModelTruncated("out of budget", tokens_in=100, tokens_out=4000),
            ChatResult(text='{"edits": [], "notes": ""}', tokens_in=20, tokens_out=10),
            ChatResult(text='{"edits": [], "notes": ""}', tokens_in=20, tokens_out=10),
        ]
    )
    result = LineEditor(llm, max_tokens=8000).run(book, paras, chapter_seq=1)

    assert [c["max_tokens"] for c in llm.calls] == [8000, 8000, 8000]
    assert [_target_count(c["user"]) for c in llm.calls] == [2, 1, 1]
    assert result.tokens_out == 4020
    assert result.tokens_in == 140


def test_single_paragraph_truncation_is_actionable(store, sample_docx):
    book, paras = ingest_docx(store, sample_docx, book_id="t")
    para = next(p for p in paras if p.kind == "body" and p.chapter_seq == 1)
    llm = ScriptedLLM([ModelTruncated("out of budget", tokens_in=10, tokens_out=4000)] * 6)

    with pytest.raises(LLMError) as excinfo:
        LineEditor(llm, max_tokens=8000).run(book, [para])

    message = str(excinfo.value)
    assert "Max output tokens" in message
    assert "8000" in message


def test_failed_run_records_cost_and_reason(store, sample_docx):
    from editorial.pipeline import run_line_edit

    ingest_docx(store, sample_docx, book_id="t")
    llm = ScriptedLLM([ModelTruncated("out of budget", tokens_in=100, tokens_out=4000)] * 20)
    editor = LineEditor(llm, max_tokens=8000)

    with pytest.raises(LLMError):
        run_line_edit(store, "t", editor=editor)

    run = store.list_runs("t")[0]
    assert run.status == "failed"
    assert run.tokens_out >= 4000
    assert "output tokens" in run.error


class PartialEditor:
    """Emits one valid batch, then dies — simulating a mid-book provider failure."""

    mode = "test"
    model = "partial"

    def run(self, book, paragraphs, *, chapter_seq=None, recent_rejections=None, on_batch=None):
        from editorial.models import EditProposal

        para = next(p for p in paragraphs if p.editable and p.kind == "body")
        proposal = EditProposal(
            paragraph_id=para.id, find=para.text.split(" ")[0], replace="Changed", category="line"
        )
        if on_batch:
            on_batch([proposal])
        raise LLMError("provider died mid-book", tokens_in=11, tokens_out=22)


def test_failed_run_keeps_completed_batches(store, sample_docx):
    from editorial.pipeline import run_line_edit

    ingest_docx(store, sample_docx, book_id="t")

    with pytest.raises(LLMError):
        run_line_edit(store, "t", editor=PartialEditor())

    run = store.list_runs("t")[0]
    assert run.status == "failed"
    assert run.edit_count == 1
    assert run.tokens_in == 11 and run.tokens_out == 22
    assert "kept" in run.error

    edits = store.list_edits(run_id=run.id)
    assert len(edits) == 1
    assert edits[0].status == "proposed"
