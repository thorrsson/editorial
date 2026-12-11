"""Continuity pass: canonical bible claims vs. manuscript passages.

Two entry points:
  * `check_continuity` scans a book/chapter and publishes a report.
  * `check_edit_continuity` audits one proposed line edit before acceptance.

The second one is the guard that matters most: a rewrite can be locally fine and
still turn grey eyes green.
"""

from __future__ import annotations

import re
from collections import Counter

from .agents.archivist import normalize_predicate
from .agents.continuity import ContinuityChecker, FlagDraft, StubContinuityChecker
from .develop import _chapters
from .models import Claim, ContinuityFlag, Decision, Edit, Entity, Paragraph, Run, utcnow
from .storage import Store

MAX_FLAGS = 300
SEVERITY = {"low", "medium", "high"}


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def _canonical(store: Store, book) -> tuple[list[Claim], list[Entity]]:
    if not book.bible_generation:
        raise ValueError("build the story bible first — continuity has nothing to check against")
    claims = store.list_claims(book.id, book.bible_generation, status="canonical")
    if not claims:
        raise ValueError(
            "the story bible has no canonical claims. Resolve disputed facts first."
        )
    return claims, store.list_entities(book.id, book.bible_generation)


def _entity_index(entities: list[Entity]) -> dict[str, Entity]:
    index: dict[str, Entity] = {}
    for ent in entities:
        for name in [ent.name, *ent.aliases]:
            key = _norm(name)
            if key:
                index.setdefault(key, ent)
    return index


def _accept_flag(
    draft: FlagDraft,
    *,
    paragraphs: list[Paragraph],
    claims: list[Claim],
    entities: list[Entity],
) -> tuple[ContinuityFlag | None, str]:
    """Validate a model flag against the text and the canonical ledger."""
    paragraph = next((p for p in paragraphs if p.id == draft.paragraph_id), None)
    if paragraph is None and draft.quote:
        exact = [p for p in paragraphs if p.text.count(draft.quote) == 1]
        paragraph = exact[0] if len(exact) == 1 else None
    if paragraph is None:
        return None, "paragraph not found"
    if not draft.quote or draft.quote not in paragraph.text:
        return None, "quote not found"

    entity = _entity_index(entities).get(_norm(draft.entity))
    if entity is None:
        return None, "unknown entity"

    predicate = normalize_predicate(draft.predicate)
    canonical = next(
        (c for c in claims if c.entity_id == entity.id and c.predicate == predicate),
        None,
    )
    if canonical is None:
        return None, "not a canonical predicate"
    if _norm(draft.found) == _norm(canonical.value):
        return None, "matches canonical value"

    return (
        ContinuityFlag(
            book_id=canonical.book_id,
            generation="",  # filled by the caller
            chapter_seq=paragraph.chapter_seq,
            paragraph_id=paragraph.id,
            entity_id=entity.id,
            subject=entity.name,
            predicate=canonical.predicate,
            expected=canonical.value,
            found=" ".join(draft.found.split())[:160],
            quote=draft.quote[:500],
            severity=draft.severity if draft.severity in SEVERITY else "medium",
            note=draft.note[:500],
        ),
        "",
    )


def _carry_flags(store: Store, book_id: str, generation: str) -> dict[tuple[str, str, str], str]:
    if not generation:
        return {}
    return {
        (_norm(f.subject), f.predicate, _norm(f.found)): f.status
        for f in store.list_flags(book_id, generation)
        if f.status in ("acknowledged", "dismissed")
    }


def check_continuity(
    store: Store,
    book_id: str,
    *,
    chapter_seq: int | None = None,
    checker=None,
    run: Run | None = None,
) -> Run:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    claims, entities = _canonical(store, book)
    all_paragraphs = store.list_paragraphs(book_id)
    chapters = _chapters(all_paragraphs, chapter_seq)
    if not chapters:
        raise ValueError("no chapter text to check")

    checker = checker or StubContinuityChecker()
    if run is None:
        run = Run(book_id=book_id, stage="continuity")
    run.stage = "continuity"
    run.model = run.model or getattr(checker, "model", None) or "stub"
    run.mode = run.mode or getattr(checker, "mode", "stub")
    run.revision = book.revision
    run.status = "running"
    run.started_at = utcnow()
    run.error = ""
    store.save_run(run)

    generation = run.id
    done = store.list_checkpoints(run.id, "continuity")
    unfinished = {chapter for chapter in chapters if str(chapter[0]) not in done}
    store.delete_flags_for_chapters(book_id, generation, unfinished)
    flags = [f for f in store.list_flags(book_id, generation) if str(f.chapter_seq) in done]
    run.progress_total = len(chapters)
    run.progress_done = len(done)
    run.edit_count = len(flags)
    store.save_run(run)
    carry = _carry_flags(store, book_id, book.continuity_generation)
    carried = 0
    rejects: Counter = Counter()
    seen: set[tuple[str, str, str]] = set()

    try:
        for seq, _title, _text in chapters:
            unit = str(seq)
            if unit in done:
                continue
            paragraphs = [
                p
                for p in all_paragraphs
                if p.chapter_seq == seq
                and p.kind == "body"
                and p.text.strip()
                and p.edit_block_reason != "scene break"
            ]
            result = checker.check(book, paragraphs, claims, entities)
            run.tokens_in += result.tokens_in
            run.tokens_out += result.tokens_out

            batch: list[ContinuityFlag] = []
            for draft in result.flags:
                flag, reason = _accept_flag(
                    draft, paragraphs=paragraphs, claims=claims, entities=entities
                )
                if flag is None:
                    rejects[reason] += 1
                    continue
                key = (flag.paragraph_id, flag.predicate, _norm(flag.found))
                if key in seen:
                    continue
                seen.add(key)
                flag.generation = generation
                prior_status = carry.get((_norm(flag.subject), flag.predicate, _norm(flag.found)))
                if prior_status:
                    flag.status = prior_status  # type: ignore[assignment]
                    carried += 1
                batch.append(flag)
                if len(flags) + len(batch) >= MAX_FLAGS:
                    break

            store.save_flags(batch)
            store.mark_checkpoint(run.id, "continuity", unit)
            done.add(unit)
            run.progress_done = min(run.progress_total, run.progress_done + 1)
            store.save_run(run)

        flags = store.list_flags(book_id, generation)
        run.edit_count = len(flags)
        by_severity = Counter(f.severity for f in flags)
        run.notes = (
            f"{len(flags)} flag(s) · {by_severity.get('high', 0)} high, "
            f"{by_severity.get('medium', 0)} medium, {by_severity.get('low', 0)} low"
        )
        if carried:
            run.notes += f" · {carried} earlier decision(s) carried forward"
        if rejects:
            top = ", ".join(f"{reason} ({n})" for reason, n in rejects.most_common(3))
            run.notes += f" · {sum(rejects.values())} rejected: {top}"

        book.continuity_generation = generation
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


def continuity_payload(store: Store, book_id: str) -> dict:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    generation = book.continuity_generation
    empty = {
        "generation": "",
        "bible_generation": book.bible_generation,
        "flags": [],
        "counts": {"flags": 0, "open": 0, "acknowledged": 0, "dismissed": 0},
        "run": None,
    }
    if not generation:
        return empty

    flags = store.list_flags(book_id, generation)
    flags.sort(key=lambda f: (f.status != "open", f.chapter_seq, f.subject.lower()))
    run = store.get_run(generation)
    return {
        "generation": generation,
        "bible_generation": book.bible_generation,
        "flags": [f.model_dump() for f in flags],
        "counts": {
            "flags": len(flags),
            "open": sum(1 for f in flags if f.status == "open"),
            "acknowledged": sum(1 for f in flags if f.status == "acknowledged"),
            "dismissed": sum(1 for f in flags if f.status == "dismissed"),
        },
        "run": run.model_dump() if run else None,
    }


def set_flag_status(store: Store, flag_id: str, action: str) -> ContinuityFlag:
    flag = store.get_flag(flag_id)
    if flag is None:
        raise KeyError(flag_id)
    book = store.get_book(flag.book_id)
    if book is None:
        raise KeyError(flag.book_id)
    if flag.generation != book.continuity_generation:
        raise ValueError("this flag belongs to an older continuity report; rebuild first")
    mapping = {"acknowledge": "acknowledged", "dismiss": "dismissed", "open": "open"}
    if action not in mapping:
        raise ValueError("action must be acknowledge, dismiss, or open")
    flag.status = mapping[action]  # type: ignore[assignment]
    store.save_flags([flag])
    store.save_decision(
        Decision(
            edit_id=flag.id,
            run_id=flag.generation,
            target_type="flag",
            action=action,
        )
    )
    return flag


def check_edit_continuity(store: Store, edit_id: str, checker=None) -> list[dict]:
    """Audit a proposed rewrite without storing anything."""
    edit = store.get_edit(edit_id)
    if edit is None:
        raise KeyError(edit_id)
    paragraph = store.get_paragraph(edit.paragraph_id)
    if paragraph is None:
        raise KeyError(edit.paragraph_id)
    book = store.get_book(edit.book_id)
    if book is None:
        raise KeyError(edit.book_id)
    claims, entities = _canonical(store, book)

    edited_text = (
        paragraph.text[: edit.char_start] + edit.replacement + paragraph.text[edit.char_end :]
    )
    revised = paragraph.model_copy(update={"text": edited_text})
    checker = checker or StubContinuityChecker()
    result = checker.check(book, [revised], claims, entities)

    out: list[dict] = []
    for draft in result.flags:
        flag, _reason = _accept_flag(
            draft, paragraphs=[revised], claims=claims, entities=entities
        )
        if flag is not None:
            payload = flag.model_dump()
            payload["generation"] = edit.run_id
            out.append(payload)
    return out
