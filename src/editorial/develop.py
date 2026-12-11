"""Developmental read: chapter cards -> editorial letter + structural queries.

Gate A lives here. A letter is advisory prose; queries are structured and can be
accepted or rejected individually, so the structural plan is explicit rather
than implied by a wall of text.
"""

from __future__ import annotations

import difflib
import re
from collections import Counter

from .agents.dev_edit import (
    CardWriter,
    DevelopmentalEditor,
    QueryDraft,
    Severity,
    StubCardWriter,
    StubDevelopmentalEditor,
)
from .bible import bible_payload
from .models import ChapterCard, Decision, DevQuery, EditorialLetter, Run, utcnow
from .storage import Store

MAX_QUERIES = 8
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2}


def _chapters(paragraphs, only: int | None = None) -> list[tuple[int, str, str]]:
    out: list[tuple[int, str, str]] = []
    seen: set[int] = set()
    for p in paragraphs:
        if p.kind != "body" or not p.text.strip():
            continue
        if p.edit_block_reason == "scene break":
            continue
        if only is not None and p.chapter_seq != only:
            continue
        if p.chapter_seq in seen:
            out[-1] = (out[-1][0], out[-1][1], out[-1][2] + "\n\n" + p.text)
            continue
        seen.add(p.chapter_seq)
        out.append((p.chapter_seq, p.chapter_title, p.text))
    return out


def develop_book(
    store: Store,
    book_id: str,
    *,
    chapter_seq: int | None = None,
    writer=None,
    editor=None,
    run: Run | None = None,
) -> Run:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    paragraphs = store.list_paragraphs(book_id)
    chapters = _chapters(paragraphs, chapter_seq)
    if not chapters:
        raise ValueError("no chapter text to read")

    writer = writer or StubCardWriter()
    editor = editor or StubDevelopmentalEditor()
    if run is None:
        run = Run(book_id=book_id, stage="develop")
    run.stage = "develop"
    run.model = run.model or getattr(writer, "model", None) or "stub"
    run.mode = run.mode or getattr(writer, "mode", "stub")
    run.revision = book.revision
    run.status = "running"
    run.started_at = utcnow()
    run.error = ""
    store.save_run(run)

    generation = run.id
    done = store.list_checkpoints(run.id, "develop")
    existing = store.list_cards(book_id, generation)
    for card in existing:
        if str(card.chapter_seq) not in done:
            store.delete_card(book_id, generation, card.chapter_seq)
    cards = sorted(
        [card for card in existing if str(card.chapter_seq) in done],
        key=lambda card: card.chapter_seq,
    )

    run.progress_total = len(chapters) + 1  # cards + the letter
    run.progress_done = len(done)
    run.edit_count = len(cards)
    store.save_run(run)
    carried = 0

    try:
        for seq, title, text in chapters:
            unit = str(seq)
            if unit in done:
                continue
            result = writer.write(book, seq, title, text, len(text.split()))
            card = ChapterCard(
                book_id=book_id,
                generation=generation,
                chapter_seq=seq,
                title=title,
                summary=result.draft.summary,
                pov=result.draft.pov,
                events=result.draft.events[:8],
                ending_hook=result.draft.ending_hook,
                tension=max(1, min(5, result.draft.tension)),
                word_count=len(text.split()),
                notes=result.draft.notes,
            )
            store.save_cards([card])
            store.mark_checkpoint(run.id, "develop", unit)
            done.add(unit)
            cards.append(card)
            cards.sort(key=lambda card: card.chapter_seq)
            run.tokens_in += result.tokens_in
            run.tokens_out += result.tokens_out
            run.progress_done = min(run.progress_total, run.progress_done + 1)
            run.edit_count = len(cards)
            store.save_run(run)

        if "letter" not in done:
            bible = bible_payload(store, book_id)
            review = editor.review(book, cards, bible)

            valid_chapters = {c.chapter_seq for c in cards}
            seen: set[tuple[int, str]] = set()
            queries: list[DevQuery] = []
            for draft in review.draft.queries:
                query = _to_query(draft, book_id, generation, valid_chapters)
                key = (query.chapter_seq, re.sub(r"[^a-z0-9]+", "-", query.issue.lower())[:80])
                if key in seen:
                    continue
                seen.add(key)
                queries.append(query)
                if len(queries) >= MAX_QUERIES:
                    break

            previous = (
                store.list_queries(book_id, book.dev_generation) if book.dev_generation else []
            )
            carried = _carry_query_decisions(queries, previous)

            store.delete_dev_outputs(book_id, generation)
            letter = EditorialLetter(
                book_id=book_id,
                generation=generation,
                content=(review.draft.letter or "_No letter was produced._")[:20000],
            )
            store.save_letter(letter)
            store.save_queries(queries)
            store.mark_checkpoint(run.id, "develop", "letter")
            done.add("letter")

            run.tokens_in += review.tokens_in
            run.tokens_out += review.tokens_out

        queries = store.list_queries(book_id, generation)
        run.progress_done = run.progress_total
        run.edit_count = len(cards)
        by_severity = Counter(q.severity for q in queries)
        run.notes = (
            f"{len(cards)} chapter cards · {len(queries)} structural queries "
            f"({by_severity.get('high', 0)} high, {by_severity.get('medium', 0)} medium, "
            f"{by_severity.get('low', 0)} low)"
        )
        if carried:
            run.notes += f" · {carried} earlier decision(s) carried forward"
        if len(done) < len(chapters) + 1:
            run.notes += f" · resumed ({len(done)} checkpoint(s))"

        book.dev_generation = generation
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


def _norm_issue(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _carry_query_decisions(queries: list[DevQuery], previous: list[DevQuery]) -> int:
    """Match new queries to old ones and keep accept/reject decisions."""
    decided = [q for q in previous if q.status in ("accepted", "rejected")]
    if not decided:
        return 0
    used: set[str] = set()
    carried = 0
    for query in queries:
        exact = next(
            (
                p
                for p in decided
                if p.id not in used
                and p.chapter_seq == query.chapter_seq
                and p.kind == query.kind
                and _norm_issue(p.issue) == _norm_issue(query.issue)
            ),
            None,
        )
        if exact is not None:
            query.status = exact.status
            used.add(exact.id)
            carried += 1
            continue
        candidates = [
            (
                difflib.SequenceMatcher(
                    None, _norm_issue(p.issue), _norm_issue(query.issue), autojunk=False
                ).ratio(),
                p,
            )
            for p in decided
            if p.id not in used and p.chapter_seq == query.chapter_seq and p.kind == query.kind
        ]
        if not candidates:
            continue
        ratio, best = max(candidates, key=lambda item: item[0])
        if ratio >= 0.82:
            query.status = best.status
            used.add(best.id)
            carried += 1
    return carried


def _to_query(draft: QueryDraft, book_id: str, generation: str, chapters: set[int]) -> DevQuery:
    kind = draft.kind if draft.kind in {"structure", "pacing", "character", "stakes", "clarity"} else "structure"
    severity = draft.severity if draft.severity in Severity else "medium"
    chapter = draft.chapter_seq if draft.chapter_seq in chapters else 0
    return DevQuery(
        book_id=book_id,
        generation=generation,
        chapter_seq=chapter,
        kind=kind,  # type: ignore[arg-type]
        severity=severity,  # type: ignore[arg-type]
        issue=" ".join(draft.issue.split())[:600],
        suggestion=" ".join(draft.suggestion.split())[:800],
        evidence=" ".join(draft.evidence.split())[:800],
    )


def dev_payload(store: Store, book_id: str) -> dict:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    generation = book.dev_generation
    empty = {
        "generation": "",
        "letter": None,
        "cards": [],
        "queries": [],
        "counts": {"chapters": 0, "queries": 0, "proposed": 0, "accepted": 0, "rejected": 0},
        "run": None,
    }
    if not generation:
        return empty

    cards = store.list_cards(book_id, generation)
    letter = store.get_letter(book_id, generation)
    queries = store.list_queries(book_id, generation)
    queries.sort(key=lambda q: (0 if q.chapter_seq == 0 else 1, q.chapter_seq, SEVERITY_ORDER.get(q.severity, 9)))
    run = store.get_run(generation)

    counts = {
        "chapters": len(cards),
        "queries": len(queries),
        "proposed": sum(1 for q in queries if q.status == "proposed"),
        "accepted": sum(1 for q in queries if q.status == "accepted"),
        "rejected": sum(1 for q in queries if q.status == "rejected"),
    }
    return {
        "generation": generation,
        "letter": letter.model_dump() if letter else None,
        "cards": [c.model_dump() for c in cards],
        "queries": [q.model_dump() for q in queries],
        "counts": counts,
        "run": run.model_dump() if run else None,
    }


def decide_query(store: Store, query_id: str, action: str, reason: str = "") -> DevQuery:
    query = store.get_query(query_id)
    if query is None:
        raise KeyError(query_id)
    book = store.get_book(query.book_id)
    if book is None:
        raise KeyError(query.book_id)
    if query.generation != book.dev_generation:
        raise ValueError("this query belongs to an older developmental read; rebuild first")
    if action not in ("accept", "reject"):
        raise ValueError("action must be 'accept' or 'reject'")
    query.status = "accepted" if action == "accept" else "rejected"  # type: ignore[assignment]
    store.save_queries([query])
    store.save_decision(
        Decision(
            edit_id=query.id,
            run_id=query.generation,
            target_type="query",
            action=action,
            reason=reason,
        )
    )
    return query
