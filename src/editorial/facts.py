"""Non-fiction claims ledger: every checkable assertion gets a source."""

from __future__ import annotations

import re
from collections import Counter

from .agents.facts import FACT_KINDS, FactDraft, FactExtractor, StubFactExtractor
from .develop import _chapters
from .models import Decision, FactClaim, Paragraph, Run, utcnow
from .storage import Store


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _carry_facts(store: Store, book_id: str, generation: str) -> dict[tuple[int, str], tuple]:
    if not generation:
        return {}
    carry: dict[tuple[int, str], tuple] = {}
    for fact in store.list_facts(book_id, generation):
        if fact.status in ("supported", "disputed"):
            carry[(fact.chapter_seq, _norm(fact.quote))] = (
                fact.status,
                fact.source,
                fact.source_url,
                fact.note,
            )
    return carry


def extract_facts(
    store: Store,
    book_id: str,
    *,
    chapter_seq: int | None = None,
    extractor=None,
    run: Run | None = None,
) -> Run:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    all_paragraphs = store.list_paragraphs(book_id)
    chapters = _chapters(all_paragraphs, chapter_seq)
    if not chapters:
        raise ValueError("no chapter text to extract claims from")

    extractor = extractor or StubFactExtractor()
    if run is None:
        run = Run(book_id=book_id, stage="facts")
    run.stage = "facts"
    run.model = run.model or getattr(extractor, "model", None) or "stub"
    run.mode = run.mode or getattr(extractor, "mode", "stub")
    run.revision = book.revision
    run.status = "running"
    run.started_at = utcnow()
    run.error = ""
    store.save_run(run)

    generation = run.id
    done = store.list_checkpoints(run.id, "facts")
    unfinished = {seq for seq, _title, _text in chapters if str(seq) not in done}
    store.delete_facts_for_chapters(book_id, generation, unfinished)
    facts = [f for f in store.list_facts(book_id, generation) if str(f.chapter_seq) in done]
    run.progress_total = len(chapters)
    run.progress_done = len(done)
    run.edit_count = len(facts)
    store.save_run(run)
    carry = _carry_facts(store, book_id, book.fact_generation)
    carried = 0
    seen: set[tuple[str, str]] = set()

    try:
        for seq, _title, _text in chapters:
            unit = str(seq)
            if unit in done:
                continue
            paragraphs = [
                p
                for p in all_paragraphs
                if p.chapter_seq == seq and p.kind == "body" and p.text.strip()
            ]
            result = extractor.extract(book, paragraphs)
            run.tokens_in += result.tokens_in
            run.tokens_out += result.tokens_out

            batch: list[FactClaim] = []
            for draft in result.claims:
                paragraph = _locate(draft.quote, paragraphs)
                if paragraph is None:
                    continue
                kind = draft.kind if draft.kind in FACT_KINDS else "other"
                key = (paragraph.id, _norm(draft.quote))
                if key in seen:
                    continue
                seen.add(key)

                fact = FactClaim(
                    book_id=book_id,
                    generation=generation,
                    chapter_seq=paragraph.chapter_seq,
                    paragraph_id=paragraph.id,
                    quote=draft.quote[:500],
                    statement=" ".join(draft.statement.split())[:500],
                    kind=kind,  # type: ignore[arg-type]
                    confidence=max(0.0, min(1.0, draft.confidence)),
                )
                prior = carry.get((paragraph.chapter_seq, _norm(draft.quote)))
                if prior:
                    status, source, source_url, note = prior
                    fact.status = status
                    fact.source = source
                    fact.source_url = source_url
                    fact.note = note
                    carried += 1
                batch.append(fact)
            store.save_facts(batch)
            store.mark_checkpoint(run.id, "facts", unit)
            done.add(unit)
            run.progress_done = min(run.progress_total, run.progress_done + 1)
            store.save_run(run)

        facts = store.list_facts(book_id, generation)
        run.edit_count = len(facts)
        by_status = Counter(f.status for f in facts)
        by_kind = Counter(f.kind for f in facts)
        run.notes = (
            f"{len(facts)} claim(s) · {by_status.get('unsupported', 0)} unsupported · "
            f"{by_status.get('supported', 0)} supported · {by_status.get('disputed', 0)} disputed"
        )
        if by_kind:
            run.notes += " · " + ", ".join(f"{k} {v}" for k, v in by_kind.most_common(4))
        if carried:
            run.notes += f" · {carried} source(s) carried forward"

        book.fact_generation = generation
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


def _locate(quote: str, paragraphs: list[Paragraph]) -> Paragraph | None:
    matches = [p for p in paragraphs if quote and p.text.count(quote) == 1]
    return matches[0] if len(matches) == 1 else None


def facts_payload(store: Store, book_id: str) -> dict:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    generation = book.fact_generation
    empty = {
        "generation": "",
        "claims": [],
        "counts": {
            "claims": 0,
            "unsupported": 0,
            "supported": 0,
            "disputed": 0,
            "unsupported_rate": 0.0,
        },
        "by_kind": {},
        "run": None,
    }
    if not generation:
        return empty

    claims = store.list_facts(book_id, generation)
    claims.sort(key=lambda f: (f.chapter_seq, f.status != "unsupported", f.id))
    by_status = Counter(f.status for f in claims)
    by_kind = Counter(f.kind for f in claims)
    total = len(claims)
    run = store.get_run(generation)
    return {
        "generation": generation,
        "claims": [f.model_dump() for f in claims],
        "counts": {
            "claims": total,
            "unsupported": by_status.get("unsupported", 0),
            "supported": by_status.get("supported", 0),
            "disputed": by_status.get("disputed", 0),
            "unsupported_rate": round(by_status.get("unsupported", 0) / total, 3) if total else 0.0,
        },
        "by_kind": dict(by_kind),
        "run": run.model_dump() if run else None,
    }


def update_fact(
    store: Store,
    fact_id: str,
    action: str,
    *,
    source: str = "",
    source_url: str = "",
    note: str = "",
) -> FactClaim:
    fact = store.get_fact(fact_id)
    if fact is None:
        raise KeyError(fact_id)
    book = store.get_book(fact.book_id)
    if book is None:
        raise KeyError(fact.book_id)
    if fact.generation != book.fact_generation:
        raise ValueError("this claim belongs to an older fact ledger; rebuild first")

    source = " ".join(source.split())[:400]
    source_url = source_url.strip()[:500]
    note = " ".join(note.split())[:500]

    if action == "support":
        if not source and not source_url:
            raise ValueError("a source is required to mark a claim supported")
        fact.status = "supported"
        fact.source = source
        fact.source_url = source_url
        fact.note = note
    elif action == "dispute":
        fact.status = "disputed"
        fact.note = note
        if source:
            fact.source = source
        if source_url:
            fact.source_url = source_url
    elif action == "unsupport":
        fact.status = "unsupported"
        fact.note = note
    else:
        raise ValueError("action must be support, dispute, or unsupport")

    store.save_facts([fact])
    store.save_decision(
        Decision(
            edit_id=fact.id,
            run_id=fact.generation,
            target_type="fact",
            action=action,
            reason=source or note,
        )
    )
    return fact
