"""Ingestion: DOCX -> Book + Paragraph rows with stable IDs."""

from __future__ import annotations

import difflib
import hashlib
import re
from collections import Counter
from pathlib import Path

from ..edits import reanchor
from ..models import Book, Paragraph, Revision, RevisionSample, Scene, utcnow
from ..storage import Store
from .docx_reader import read_docx
from .ids import normalize, paragraph_id


BOOK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def slugify(value: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return slug or "book"


def validate_book_id(book_id: str) -> str:
    if not BOOK_ID_RE.match(book_id):
        raise ValueError("book id must match ^[a-z0-9][a-z0-9-]{0,63}$")
    return book_id


def ingest_docx(
    store: Store,
    path: str | Path,
    *,
    book_id: str | None = None,
    author: str = "",
    title: str | None = None,
    style_sheet: str = "",
    voice_samples: list[str] | None = None,
    audience: str = "",
) -> tuple[Book, list[Paragraph]]:
    path = Path(path)
    parsed = read_docx(path)
    book_id = validate_book_id(book_id or slugify(path.stem))

    existing = store.get_book(book_id)
    revision = existing.revision + 1 if existing else 1
    previous = store.list_paragraphs(book_id, revision=existing.revision) if existing else []
    previous_words = existing.word_count if existing else 0
    if existing:
        store.set_paragraphs_active(book_id, existing.revision, False)

    occurrences: Counter[tuple[int, str]] = Counter()
    paragraphs: list[Paragraph] = []
    for pp in parsed.paragraphs:
        key = (pp.chapter_seq, normalize(pp.text))
        occ = occurrences[key]
        occurrences[key] += 1
        paragraphs.append(
            Paragraph(
                id=paragraph_id(book_id, pp.chapter_seq, pp.text, occ),
                book_id=book_id,
                chapter_seq=pp.chapter_seq,
                chapter_title=pp.chapter_title,
                seq=pp.seq,
                docx_index=pp.docx_index,
                text=pp.text,
                style=pp.style,
                kind=pp.kind,  # type: ignore[arg-type]
                editable=pp.editable,
                edit_block_reason=pp.block_reason,
                scene_seq=pp.scene_seq,
                revision=revision,
                active=True,
            )
        )

    book = Book(
        id=book_id,
        title=title or parsed.title,
        author=author or (existing.author if existing else ""),
        source_path=str(path.resolve()),
        word_count=parsed.word_count,
        revision=revision,
        chapter_detection=parsed.chapter_detection,
        warnings=parsed.warnings,
        style_sheet=style_sheet or (existing.style_sheet if existing else ""),
        voice_samples=voice_samples if voice_samples is not None else (existing.voice_samples if existing else []),
        bible_generation=existing.bible_generation if existing else "",
        dev_generation=existing.dev_generation if existing else "",
        continuity_generation=existing.continuity_generation if existing else "",
        audience=audience or (existing.audience if existing else ""),
        created_at=existing.created_at if existing else utcnow(),
    )

    store.save_book(book)
    store.add_paragraphs(paragraphs)
    store.save_scenes(_build_scenes(book_id, revision, paragraphs))

    reanchored = stale = 0
    if existing:
        reanchored, stale = _reanchor_pending(store, book_id, paragraphs, existing.revision)

    store.save_revision(
        _build_revision(
            book_id=book_id,
            number=revision,
            source_path=str(path.resolve()),
            previous=previous,
            current=paragraphs,
            previous_words=previous_words,
            current_words=book.word_count,
            reanchored=reanchored,
            stale=stale,
        )
    )
    return book, paragraphs


def _build_scenes(book_id: str, revision: int, paragraphs: list[Paragraph]) -> list[Scene]:
    groups: dict[tuple[int, int], list[Paragraph]] = {}
    for paragraph in paragraphs:
        if paragraph.kind != "body":
            continue
        groups.setdefault((paragraph.chapter_seq, paragraph.scene_seq), []).append(paragraph)

    scenes: list[Scene] = []
    for (chapter_seq, scene_seq), group in sorted(groups.items()):
        prose = [p for p in group if p.edit_block_reason != "scene break"]
        if not prose:
            continue
        digest = hashlib.blake2b(
            f"{book_id}|{revision}|{chapter_seq}|{scene_seq}".encode(), digest_size=6
        ).hexdigest()
        scenes.append(
            Scene(
                id=f"sc_{digest}",
                book_id=book_id,
                revision=revision,
                chapter_seq=chapter_seq,
                seq=scene_seq,
                title=f"Scene {scene_seq + 1}",
                start_paragraph_id=prose[0].id,
                end_paragraph_id=prose[-1].id,
                word_count=sum(len(p.text.split()) for p in prose),
            )
        )
    return scenes


def _truncate(text: str, limit: int = 240) -> str:
    clean = " ".join(text.split())
    return clean if len(clean) <= limit else clean[:limit] + "…"


def _build_revision(
    *,
    book_id: str,
    number: int,
    source_path: str,
    previous: list[Paragraph],
    current: list[Paragraph],
    previous_words: int,
    current_words: int,
    reanchored: int,
    stale: int,
) -> Revision:
    # Headings are structural; count and sample body paragraphs only.
    previous_body = [p for p in previous if p.kind == "body"]
    current_body = [p for p in current if p.kind == "body"]
    old_ids = {p.id for p in previous_body}
    new_ids = {p.id for p in current_body}
    unchanged = len(old_ids & new_ids)
    removed = [p for p in previous_body if p.id not in new_ids]
    added = [p for p in current_body if p.id not in old_ids]

    # Pair a removed paragraph with the most similar added paragraph in the same
    # chapter: that is a rewrite, not a deletion plus an addition.
    candidates: list[tuple[float, Paragraph, Paragraph]] = []
    for old in removed:
        for new in added:
            if old.chapter_seq != new.chapter_seq:
                continue
            ratio = difflib.SequenceMatcher(None, old.text, new.text, autojunk=False).ratio()
            if ratio >= 0.55:
                candidates.append((ratio, old, new))
    candidates.sort(key=lambda item: item[0], reverse=True)

    used_old: set[str] = set()
    used_new: set[str] = set()
    pairs: list[tuple[Paragraph, Paragraph]] = []
    for _ratio, old, new in candidates:
        if old.id in used_old or new.id in used_new:
            continue
        used_old.add(old.id)
        used_new.add(new.id)
        pairs.append((old, new))

    removed_only = [p for p in removed if p.id not in used_old]
    added_only = [p for p in added if p.id not in used_new]

    old_titles = [p.text.strip() for p in previous if p.kind == "heading"]
    new_titles = [p.text.strip() for p in current if p.kind == "heading"]
    chapters_added = [t for t in new_titles if t and t not in old_titles]
    chapters_removed = [t for t in old_titles if t and t not in new_titles]

    samples: list[RevisionSample] = []
    for old, new in pairs[:4]:
        samples.append(
            RevisionSample(
                kind="modified",
                chapter_seq=new.chapter_seq,
                before=_truncate(old.text),
                after=_truncate(new.text),
            )
        )
    for p in added_only[:2]:
        samples.append(RevisionSample(kind="added", chapter_seq=p.chapter_seq, after=_truncate(p.text)))
    for p in removed_only[:2]:
        samples.append(RevisionSample(kind="removed", chapter_seq=p.chapter_seq, before=_truncate(p.text)))

    return Revision(
        book_id=book_id,
        number=number,
        source_path=source_path,
        word_count=current_words,
        paragraph_count=len(current),
        words_before=previous_words,
        unchanged=unchanged,
        added=len(added_only),
        removed=len(removed_only),
        changed=len(pairs),
        edits_reanchored=reanchored,
        edits_stale=stale,
        chapters_added=chapters_added,
        chapters_removed=chapters_removed,
        samples=samples,
    )


def _reanchor_pending(
    store: Store,
    book_id: str,
    new_paragraphs: list[Paragraph],
    old_revision: int,
) -> tuple[int, int]:
    """Keep pending edits alive across a re-upload where possible.

    Unchanged text keeps its content-derived ID, so those edits need nothing.
    For changed paragraphs we fuzzy-match once; anything ambiguous is marked
    stale rather than silently re-pointed.
    """
    old_paras = {p.id: p for p in store.list_paragraphs(book_id, revision=old_revision)}
    new_ids = {p.id for p in new_paragraphs}
    reanchored = stale = 0

    for edit in store.list_edits(book_id=book_id, status="proposed"):
        if edit.paragraph_id in new_ids:
            continue
        old = old_paras.get(edit.paragraph_id)
        if old is None:
            store.set_edit_status(edit.id, "stale", "paragraph no longer present")
            stale += 1
            continue
        candidates = [
            p for p in new_paragraphs if p.chapter_seq == old.chapter_seq and p.editable
        ]
        match = reanchor(
            original_text=old.text,
            original=edit.original,
            replacement=edit.replacement,
            candidates=candidates,
        )
        if match is None:
            store.set_edit_status(edit.id, "stale", "manuscript text changed; could not re-anchor")
            stale += 1
            continue
        para, start = match
        edit.paragraph_id = para.id
        edit.char_start = start
        edit.char_end = start + len(edit.original)
        store.save_edits([edit])
        reanchored += 1

    return reanchored, stale
