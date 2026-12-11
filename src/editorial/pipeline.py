"""Application service layer: run a pass, decide on edits, export.

The CLI and the HTTP API both call these functions, so behaviour cannot drift
between them.
"""

from __future__ import annotations

import re
from pathlib import Path

from .agents.line_edit import EditPassResult, StubLineEditor, build_batches
from .edits import resolve_proposals
from .export.accept import resolve_all_revisions
from .export.tracked_changes import ExportReport, export_tracked_changes
from .models import Book, Decision, Edit, Rejection, Run, utcnow
from .storage import Store


def run_line_edit(
    store: Store,
    book_id: str,
    *,
    chapter_seq: int | None = None,
    editor=None,
    run: Run | None = None,
) -> Run:
    book = _book(store, book_id)
    paragraphs = store.list_paragraphs(book_id)
    if not paragraphs:
        raise ValueError(f"book {book_id!r} has no paragraphs; ingest it first")

    editor = editor or StubLineEditor()
    if run is None:
        run = Run(book_id=book_id, stage="line_edit")
    run.model = run.model or getattr(editor, "model", None) or "stub"
    run.mode = run.mode or getattr(editor, "mode", "stub")
    run.revision = book.revision
    run.status = "running"
    run.started_at = utcnow()
    run.error = ""
    store.save_run(run)
    saved: list[Edit] = []
    rejected: list[Rejection] = []

    try:
        pending = {
            e.paragraph_id
            for status in ("proposed", "accepted")
            for e in store.list_edits(book_id=book_id, status=status)
            if e.category == "line"
        }
        scoped = [
            p
            for p in paragraphs
            if (chapter_seq is None or p.chapter_seq == chapter_seq) and p.id not in pending
        ]
        prior_edits = len(store.list_edits(run_id=run.id))
        run.progress_total = len(build_batches(scoped))
        store.save_run(run)
        recent = store.list_edits(book_id=book_id, status="rejected")[-15:]

        def persist(batch_proposals):
            """Commit each finished batch immediately.

            A failure at chapter 40 must not discard chapters 1-39. Edits from
            completed batches stay reviewable even when the run dies later.
            """
            edits, rejects = resolve_proposals(
                run_id=run.id,
                book_id=book_id,
                proposals=batch_proposals,
                paragraphs=paragraphs,
                skip_paragraph_ids=pending,
            )
            if edits:
                store.save_edits(edits)
                saved.extend(edits)
                pending.update(e.paragraph_id for e in edits)
            rejected.extend(rejects)
            run.progress_done += 1
            run.edit_count = prior_edits + len(saved)
            run.rejected_proposals = len(rejected)
            store.save_run(run)

        result: EditPassResult = editor.run(
            book, scoped, recent_rejections=recent, on_batch=persist
        )

        run.progress_done = max(run.progress_done, run.progress_total)
        run.edit_count = len(store.list_edits(run_id=run.id))
        run.rejected_proposals = len(rejected)
        run.tokens_in = result.tokens_in
        run.tokens_out = result.tokens_out
        run.notes = result.notes
        run.status = "done"
        run.finished_at = utcnow()
        store.save_run(run)
        return run
    except Exception as exc:
        run.status = "failed"
        message = str(exc)[:1800]
        if saved:
            message += (
                f"\n\n{len(saved)} edit(s) from completed batches were kept "
                f"and can be reviewed in this run."
            )
        run.error = message
        run.edit_count = len(saved)
        run.rejected_proposals = len(rejected)
        run.tokens_in = getattr(exc, "tokens_in", 0)
        run.tokens_out = getattr(exc, "tokens_out", 0)
        run.finished_at = utcnow()
        store.save_run(run)
        raise


def decide(store: Store, edit_id: str, action: str, reason: str = "", actor: str = "editor") -> Edit:
    edit = store.get_edit(edit_id)
    if edit is None:
        raise KeyError(edit_id)
    if action not in ("accept", "reject"):
        raise ValueError("action must be 'accept' or 'reject'")
    status = "accepted" if action == "accept" else "rejected"
    updated = store.set_edit_status(edit_id, status, reason)
    store.save_decision(
        Decision(edit_id=edit_id, run_id=edit.run_id, actor=actor, action=action, reason=reason)  # type: ignore[arg-type]
    )
    return updated


_EXPORT_PRECEDENCE = {"continuity": 0, "structural": 1, "line": 2, "copy": 3}


def _resolve_export_conflicts(edits: list[Edit]) -> list[Edit]:
    """Keep accepted edits non-overlapping within each paragraph.

    Line edits outrank copy fixes on the same span. Without this, two accepted
    runs can produce overlapping spans and the OOXML rebuilder would apply both.
    """
    grouped: dict[str, list[Edit]] = {}
    for edit in edits:
        grouped.setdefault(edit.paragraph_id, []).append(edit)

    kept: list[Edit] = []
    for group in grouped.values():
        ordered = sorted(
            group,
            key=lambda e: (_EXPORT_PRECEDENCE.get(e.category, 9), e.char_start, e.created_at),
        )
        accepted: list[Edit] = []
        for edit in ordered:
            if any(
                edit.char_start < other.char_end and edit.char_end > other.char_start
                for other in accepted
            ):
                continue
            accepted.append(edit)
        kept.extend(accepted)
    return kept


def export_book(
    store: Store,
    book_id: str,
    out_path: str | Path,
    *,
    author: str = "Editorial Fleet",
) -> tuple[ExportReport, Path | None]:
    book = _book(store, book_id)
    paragraphs = store.list_paragraphs(book_id)
    accepted = _resolve_export_conflicts(
        store.list_edits(book_id=book_id, status="accepted")
    )
    if not accepted:
        raise ValueError("no accepted edits to export")

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    report = export_tracked_changes(
        source_path=book.source_path,
        out_path=out_path,
        paragraphs=paragraphs,
        edits=accepted,
        author=author,
    )

    clean: Path | None = None
    if report.edits_applied:
        clean = out_path.with_name(f"{out_path.stem}-clean{out_path.suffix}")
        resolve_all_revisions(out_path, clean, accept=True)
    return report, clean


_TOKEN_RE = re.compile(r"\S+\s*")


def word_diff(original: str, replacement: str) -> list[dict[str, str]]:
    import difflib

    a, b = _TOKEN_RE.findall(original), _TOKEN_RE.findall(replacement)
    out: list[dict[str, str]] = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=a, b=b, autojunk=False).get_opcodes():
        if tag == "equal":
            out.append({"op": "equal", "text": "".join(a[i1:i2])})
            continue
        if i2 > i1:
            out.append({"op": "del", "text": "".join(a[i1:i2])})
        if j2 > j1:
            out.append({"op": "ins", "text": "".join(b[j1:j2])})
    return out


def review_payload(store: Store, run_id: str) -> dict:
    run = store.get_run(run_id)
    if run is None:
        raise KeyError(run_id)
    book = _book(store, run.book_id)
    paragraphs = {p.id: p for p in store.list_paragraphs(run.book_id)}
    edits = store.list_edits(run_id=run_id)
    edits.sort(key=lambda e: (paragraphs[e.paragraph_id].docx_index if e.paragraph_id in paragraphs else 10**9, e.char_start))

    items = []
    for e in edits:
        p = paragraphs.get(e.paragraph_id)
        items.append(
            {
                **e.model_dump(),
                "diff": word_diff(e.original, e.replacement),
                "paragraph": {
                    "id": e.paragraph_id,
                    "chapter_seq": p.chapter_seq if p else -1,
                    "chapter_title": p.chapter_title if p else "",
                    "seq": p.seq if p else -1,
                    "scene_seq": p.scene_seq if p else 0,
                    "text": p.text if p else "",
                },
            }
        )

    counts = {"proposed": 0, "accepted": 0, "rejected": 0, "stale": 0, "invalid": 0}
    for e in edits:
        counts[e.status] = counts.get(e.status, 0) + 1

    return {
        "run": run.model_dump(),
        "book": {"id": book.id, "title": book.title, "author": book.author, "warnings": book.warnings},
        "items": items,
        "counts": counts,
    }


def _book(store: Store, book_id: str) -> Book:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(f"unknown book {book_id!r}")
    return book
