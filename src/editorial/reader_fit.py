"""Reader-fit pass: score each chapter the way its intended reader would."""

from __future__ import annotations

from collections import Counter

from .agents.reader_fit import FitDraft, PointDraft, ReaderFit, StubReaderFit
from .develop import _chapters
from .models import ChapterFit, FitPoint, Paragraph, Run, utcnow
from .storage import Store

SCORE_FIELDS = ("engagement", "clarity", "tension", "emotional_impact", "hook")


def _points(items: list[PointDraft], kind: str, paragraphs: list[Paragraph]) -> list[FitPoint]:
    out: list[FitPoint] = []
    for item in items[:3]:
        paragraph = next((p for p in paragraphs if p.text.count(item.quote) == 1), None)
        if paragraph is None:
            continue
        out.append(
            FitPoint(
                kind=kind,  # type: ignore[arg-type]
                quote=item.quote[:400],
                why=item.why[:400],
                paragraph_id=paragraph.id,
            )
        )
    return out


def measure_reader_fit(
    store: Store,
    book_id: str,
    *,
    chapter_seq: int | None = None,
    measurer=None,
    run: Run | None = None,
) -> Run:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    chapters = _chapters(store.list_paragraphs(book_id), chapter_seq)
    if not chapters:
        raise ValueError("no chapter text to read")

    measurer = measurer or StubReaderFit()
    if run is None:
        run = Run(book_id=book_id, stage="reader")
    run.stage = "reader"
    run.model = run.model or getattr(measurer, "model", None) or "stub"
    run.mode = run.mode or getattr(measurer, "mode", "stub")
    run.revision = book.revision
    run.status = "running"
    run.started_at = utcnow()
    run.error = ""
    store.save_run(run)

    generation = run.id
    done = store.list_checkpoints(run.id, "reader")
    unfinished = {seq for seq, _title, _text in chapters if str(seq) not in done}
    for seq in unfinished:
        store.delete_fit(book_id, generation, seq)
    fits = [fit for fit in store.list_fits(book_id, generation) if str(fit.chapter_seq) in done]
    run.progress_total = len(chapters)
    run.progress_done = len(done)
    run.edit_count = len(fits)
    store.save_run(run)
    audience = book.audience or "a general adult reader"
    all_paragraphs = store.list_paragraphs(book_id)

    try:
        for seq, title, _text in chapters:
            unit = str(seq)
            if unit in done:
                continue
            paragraphs = [
                p
                for p in all_paragraphs
                if p.chapter_seq == seq and p.kind == "body" and p.text.strip()
            ]
            result = measurer.measure(book, paragraphs, audience)
            draft: FitDraft = result.draft
            fit = ChapterFit(
                book_id=book_id,
                generation=generation,
                chapter_seq=seq,
                title=title,
                word_count=sum(len(p.text.split()) for p in paragraphs),
                engagement=draft.engagement,
                clarity=draft.clarity,
                tension=draft.tension,
                emotional_impact=draft.emotional_impact,
                hook=draft.hook,
                summary=draft.summary[:800],
                points=_points(draft.confusion, "confusion", paragraphs)
                + _points(draft.stop, "stop", paragraphs),
            )
            store.save_fits([fit])
            store.mark_checkpoint(run.id, "reader", unit)
            done.add(unit)
            run.tokens_in += result.tokens_in
            run.tokens_out += result.tokens_out
            run.progress_done = min(run.progress_total, run.progress_done + 1)
            run.edit_count = len(fits)
            store.save_run(run)

        fits = store.list_fits(book_id, generation)
        run.edit_count = len(fits)
        averages = {
            field: round(sum(getattr(f, field) for f in fits) / len(fits), 2)
            for field in SCORE_FIELDS
        }
        points = Counter(p.kind for f in fits for p in f.points)
        run.notes = (
            f"{len(fits)} chapters · engagement {averages['engagement']}/5 · "
            f"clarity {averages['clarity']}/5 · "
            f"{points.get('confusion', 0)} confusion, {points.get('stop', 0)} stop point(s)"
        )
        book.reader_generation = generation
        store.save_book(book)
        run.status = "done"
        run.finished_at = utcnow()
        store.save_run(run)
        return run
    except Exception as exc:
        run.status = "failed"
        run.error = str(exc)[:2000]
        run.tokens_in = getattr(exc, "tokens_in", run.tokens_in)
        run.tokens_out = getattr(exc, "tokens_out", run.tokens_out)
        run.finished_at = utcnow()
        store.save_run(run)
        raise


def reader_payload(store: Store, book_id: str) -> dict:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    generation = book.reader_generation
    empty = {
        "generation": "",
        "fits": [],
        "averages": {field: 0 for field in SCORE_FIELDS},
        "counts": {"chapters": 0, "confusion": 0, "stop": 0},
        "run": None,
        "audience": book.audience,
    }
    if not generation:
        return empty

    fits = store.list_fits(book_id, generation)
    fits.sort(key=lambda f: f.chapter_seq)
    averages = {
        field: round(sum(getattr(f, field) for f in fits) / len(fits), 2) if fits else 0
        for field in SCORE_FIELDS
    }
    run = store.get_run(generation)
    return {
        "generation": generation,
        "fits": [f.model_dump() for f in fits],
        "averages": averages,
        "counts": {
            "chapters": len(fits),
            "confusion": sum(1 for f in fits for p in f.points if p.kind == "confusion"),
            "stop": sum(1 for f in fits for p in f.points if p.kind == "stop"),
        },
        "run": run.model_dump() if run else None,
        "audience": book.audience,
    }
