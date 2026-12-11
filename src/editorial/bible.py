"""Story bible: build an append-only claims ledger and resolve contradictions.

Generation model:
  * every build gets a generation id (its run id)
  * claims/entities are written under that generation as they are extracted
  * only a successful build is *published* (`book.bible_generation`)
  * a failed build leaves the previous bible intact and its partial rows are
    deleted

Contradictions are never resolved by overwriting. Two claims with the same
entity and predicate but different values are both marked `disputed` until a
human chooses one.
"""

from __future__ import annotations

import re
from collections import Counter, defaultdict

from .agents.archivist import (
    ALLOWED_PREDICATES,
    ENTITY_KINDS,
    BiblePassResult,
    StubArchivist,
    normalize_predicate,
)
from .models import Book, Claim, Decision, Entity, Paragraph, Run, utcnow
from .storage import Store


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", " ", (text or "").lower()).strip()


def _norm_value(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


def _apply_entities(
    extracted,
    *,
    book: Book,
    generation: str,
    chapter_seq: int,
    entities: list[Entity],
    index: dict[str, str],
) -> tuple[list[Entity], list[Entity]]:
    created: list[Entity] = []
    touched: dict[str, Entity] = {}

    for item in extracted:
        name = item.name.strip()
        keys = {_norm(name)} | {_norm(a) for a in item.aliases}
        keys.discard("")
        if not keys:
            continue

        match_ids = {index[k] for k in keys if k in index}
        if match_ids:
            ent = next(e for e in entities if e.id in match_ids)
            for k in keys:
                index.setdefault(k, ent.id)
            for alias in [name, *item.aliases]:
                a = alias.strip()
                if a and _norm(a) != _norm(ent.name) and a not in ent.aliases:
                    ent.aliases.append(a)
            touched[ent.id] = ent
            continue

        kind = item.kind if item.kind in ENTITY_KINDS else "character"
        ent = Entity(
            book_id=book.id,
            generation=generation,
            kind=kind,  # type: ignore[arg-type]
            name=name,
            aliases=[a.strip() for a in item.aliases if a.strip() and _norm(a) != _norm(name)],
            first_chapter=chapter_seq,
        )
        entities.append(ent)
        created.append(ent)
        for k in keys:
            index[k] = ent.id
        index[_norm(name)] = ent.id

    return created, list(touched.values())


def _carry_bible(store: Store, book_id: str, generation: str) -> dict[tuple[str, str, str], str]:
    """Editorial decisions from the previous bible, keyed by fact, not row id."""
    if not generation:
        return {}
    entities = {e.id: e for e in store.list_entities(book_id, generation)}
    carry: dict[tuple[str, str, str], str] = {}
    for claim in store.list_claims(book_id, generation):
        if claim.status not in ("canonical", "superseded"):
            continue
        names = {claim.subject}
        entity = entities.get(claim.entity_id)
        if entity:
            names.update([entity.name, *entity.aliases])
        for name in names:
            carry[(_norm(name), claim.predicate, _norm_value(claim.value))] = claim.status
    return carry


def _apply_claims(
    extracted,
    *,
    book: Book,
    generation: str,
    paragraphs: list[Paragraph],
    index: dict[str, str],
    entities_by_id: dict[str, Entity],
    by_key: dict[tuple[str, str], list[Claim]],
    carry: dict[tuple[str, str, str], str] | None = None,
) -> tuple[list[Claim], list[Claim], Counter, int]:
    by_para = {p.id: p for p in paragraphs}
    new_claims: list[Claim] = []
    touched: dict[str, Claim] = {}
    rejects: Counter = Counter()
    carried = 0
    carry = carry or {}

    for item in extracted:
        para = by_para.get(item.paragraph_id)
        if para is None and item.quote:
            exact = [p for p in paragraphs if p.text.count(item.quote) == 1]
            para = exact[0] if len(exact) == 1 else None
        if para is None:
            rejects["paragraph not found"] += 1
            continue
        if not item.quote or item.quote not in para.text:
            rejects["quote not found"] += 1
            continue

        predicate = normalize_predicate(item.predicate)
        if predicate not in ALLOWED_PREDICATES:
            rejects[f"predicate not allowed: {predicate or '(empty)'}"] += 1
            continue

        entity_id = index.get(_norm(item.subject))
        if not entity_id:
            rejects["unknown subject"] += 1
            continue

        value = " ".join(item.value.split())[:120]
        if not value:
            rejects["empty value"] += 1
            continue

        key = (entity_id, predicate)
        prior = [c for c in by_key.get(key, []) if c.status != "superseded"]
        normalized = _norm_value(value)
        if any(_norm_value(c.value) == normalized for c in prior):
            continue  # same fact, already recorded

        entity = entities_by_id[entity_id]
        carried_status = None
        for name in [entity.name, *entity.aliases, item.subject]:
            carried_status = carry.get((_norm(name), predicate, normalized))
            if carried_status:
                break

        claim = Claim(
            book_id=book.id,
            generation=generation,
            entity_id=entity_id,
            subject=entity.name,
            predicate=predicate,
            value=value,
            paragraph_id=para.id,
            chapter_seq=para.chapter_seq,
            quote=item.quote,
            confidence=max(0.0, min(1.0, item.confidence)),
        )

        if carried_status == "superseded":
            claim.status = "superseded"
            claim.note = "kept superseded from an earlier revision"
            by_key.setdefault(key, []).append(claim)
            new_claims.append(claim)
            carried += 1
            continue

        conflicts = [c for c in prior if c.status in ("canonical", "disputed")]
        if conflicts:
            claim.status = "disputed"
            claim.note = "conflicts with " + ", ".join(c.id for c in conflicts[:3])
            for other in conflicts:
                if other.status == "canonical":
                    other.status = "disputed"
                other.note = (
                    (other.note + "; ") if other.note else ""
                ) + f"conflicts with {claim.id}"
                touched[other.id] = other

        by_key.setdefault(key, []).append(claim)
        new_claims.append(claim)

    return new_claims, list(touched.values()), rejects, carried


def build_bible(
    store: Store,
    book_id: str,
    *,
    chapter_seq: int | None = None,
    archivist=None,
    run: Run | None = None,
) -> Run:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    paragraphs = store.list_paragraphs(book_id)
    if chapter_seq is not None:
        paragraphs = [p for p in paragraphs if p.chapter_seq == chapter_seq]
    if not paragraphs:
        raise ValueError("book has no paragraphs")

    archivist = archivist or StubArchivist()
    if run is None:
        run = Run(book_id=book_id, stage="bible")
    run.stage = "bible"
    run.model = run.model or getattr(archivist, "model", None) or "stub"
    run.mode = run.mode or getattr(archivist, "mode", "stub")
    run.revision = book.revision
    run.status = "running"
    run.started_at = utcnow()
    run.error = ""
    store.save_run(run)

    generation = run.id
    chapters = sorted({p.chapter_seq for p in paragraphs})
    done = store.list_checkpoints(run.id, "bible")
    entities = store.list_entities(book_id, generation)
    index: dict[str, str] = {}
    for entity in entities:
        for name in [entity.name, *entity.aliases]:
            key = _norm(name)
            if key:
                index[key] = entity.id

    unfinished = {chapter for chapter in chapters if str(chapter) not in done}
    store.delete_claims_for_chapters(book_id, generation, unfinished)
    claims = [c for c in store.list_claims(book_id, generation) if str(c.chapter_seq) in done]
    by_key: dict[tuple[str, str], list[Claim]] = defaultdict(list)
    for claim in claims:
        by_key[(claim.entity_id, claim.predicate)].append(claim)

    rejects: Counter = Counter()
    carried = 0
    carry = _carry_bible(store, book_id, book.bible_generation)
    last_notes = ""

    run.progress_total = len(chapters)
    run.progress_done = len(done)
    run.edit_count = len(claims)
    store.save_run(run)

    try:
        for chapter in chapters:
            unit = str(chapter)
            if unit in done:
                continue
            chapter_paragraphs = [p for p in paragraphs if p.chapter_seq == chapter]
            result: BiblePassResult = archivist.run(book, chapter_paragraphs, entities)
            run.tokens_in += result.tokens_in
            run.tokens_out += result.tokens_out

            created, touched = _apply_entities(
                result.extraction.entities,
                book=book,
                generation=generation,
                chapter_seq=chapter,
                entities=entities,
                index=index,
            )
            entities_by_id = {e.id: e for e in entities}
            new_claims, touched_claims, chapter_rejects, chapter_carried = _apply_claims(
                result.extraction.claims,
                book=book,
                generation=generation,
                paragraphs=chapter_paragraphs,
                index=index,
                entities_by_id=entities_by_id,
                by_key=by_key,
                carry=carry,
            )
            rejects.update(chapter_rejects)
            carried += chapter_carried
            claims.extend(new_claims)

            if created or touched:
                store.save_entities(created + touched)
            if new_claims or touched_claims:
                store.save_claims(new_claims + touched_claims)
            store.mark_checkpoint(run.id, "bible", unit)
            done.add(unit)

            run.progress_done = min(run.progress_total, run.progress_done + 1)
            run.edit_count = len(claims)
            last_notes = result.extraction.notes or last_notes
            store.save_run(run)

        claims = store.list_claims(book_id, generation)
        entities = store.list_entities(book_id, generation)
        contradiction_groups = len(
            {(c.entity_id, c.predicate) for c in claims if c.status == "disputed"}
        )
        run.notes = (
            f"{len(entities)} entities · {len(claims)} claims · "
            f"{contradiction_groups} contradiction(s)"
        )
        if carried:
            run.notes += f" · {carried} earlier editorial decision(s) carried forward"
        if rejects:
            top = ", ".join(f"{reason} ({n})" for reason, n in rejects.most_common(4))
            run.notes += f" · {sum(rejects.values())} claim(s) rejected: {top}"
        if last_notes:
            run.notes = (run.notes + " · " + last_notes)[:1500]

        book.bible_generation = generation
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


def bible_payload(store: Store, book_id: str) -> dict:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    generation = book.bible_generation
    empty = {
        "generation": "",
        "entities": [],
        "claims": [],
        "disputes": [],
        "counts": {"entities": 0, "claims": 0, "disputed": 0, "contradictions": 0},
        "run": None,
    }
    if not generation:
        return empty

    entities = store.list_entities(book_id, generation)
    claims = store.list_claims(book_id, generation)
    entities.sort(key=lambda e: e.name.lower())
    claims.sort(key=lambda c: (c.chapter_seq, c.subject.lower(), c.predicate))

    by_id = {e.id: e for e in entities}
    grouped: dict[tuple[str, str], list[Claim]] = defaultdict(list)
    for claim in claims:
        grouped[(claim.entity_id, claim.predicate)].append(claim)

    disputes = []
    for (entity_id, predicate), group in grouped.items():
        if not any(c.status == "disputed" for c in group):
            continue
        disputes.append(
            {
                "entity_id": entity_id,
                "entity": by_id[entity_id].name if entity_id in by_id else "?",
                "kind": by_id[entity_id].kind if entity_id in by_id else "concept",
                "predicate": predicate,
                "claims": [c.model_dump() for c in group if c.status != "superseded"],
            }
        )
    disputes.sort(key=lambda d: (d["entity"].lower(), d["predicate"]))

    run = store.get_run(generation)
    return {
        "generation": generation,
        "entities": [e.model_dump() for e in entities],
        "claims": [c.model_dump() for c in claims],
        "disputes": disputes,
        "counts": {
            "entities": len(entities),
            "claims": len(claims),
            "disputed": sum(1 for c in claims if c.status == "disputed"),
            "contradictions": len(disputes),
        },
        "run": run.model_dump() if run else None,
    }


def resolve_claim(store: Store, claim_id: str, action: str) -> Claim:
    claim = store.get_claim(claim_id)
    if claim is None:
        raise KeyError(claim_id)
    book = store.get_book(claim.book_id)
    if book is None:
        raise KeyError(claim.book_id)
    if claim.generation != book.bible_generation:
        raise ValueError("this claim belongs to an older bible generation; rebuild first")

    group = [
        c
        for c in store.list_claims(claim.book_id, claim.generation)
        if c.entity_id == claim.entity_id and c.predicate == claim.predicate
    ]
    touched: list[Claim] = []

    if action == "canonical":
        claim.status = "canonical"
        claim.note = ""
        for other in group:
            if other.id != claim.id and other.status != "superseded":
                other.status = "superseded"
                other.note = f"superseded by {claim.id}"
                touched.append(other)
    elif action == "discard":
        claim.status = "superseded"
        claim.note = "discarded by editor"
        remaining = [c for c in group if c.id != claim.id and c.status != "superseded"]
        if len(remaining) == 1:
            remaining[0].status = "canonical"
            remaining[0].note = ""
            touched.append(remaining[0])
    else:
        raise ValueError("action must be 'canonical' or 'discard'")

    store.save_claims([claim, *touched])
    store.save_decision(
        Decision(
            edit_id=claim.id,
            run_id=claim.generation,
            target_type="claim",
            action=action,
        )
    )
    return claim
