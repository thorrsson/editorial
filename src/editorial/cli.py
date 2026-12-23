"""`ed` — command line for Editorial."""

from __future__ import annotations

import argparse
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from . import auth, config
from .bible import bible_payload, build_bible
from .continuity import check_continuity, continuity_payload
from .copyedit import copyedit_book
from .db import is_postgres
from .develop import develop_book, dev_payload
from .facts import facts_payload, extract_facts, update_fact
from .export.reports import render_docx, render_facts_csv, render_markdown, write_report
from .ai_tells import ai_payload, analyze_ai_tells
from .ingest.service import ingest_docx
from .models import utcnow
from .pipeline import decide, export_book, review_payload, run_line_edit
from .storage import Store


def _store(args) -> Store:
    dsn = str(args.db) if getattr(args, "db", None) else config.database_dsn()
    if not dsn.startswith(("postgres://", "postgresql://")):
        dsn = str(Path(dsn).expanduser())
    return Store(dsn)


def _print_warnings(book) -> None:
    for w in book.warnings:
        print(f"  ! {w}")


def cmd_ingest(args) -> int:
    store = _store(args)
    style = Path(args.style).read_text(encoding="utf-8") if args.style else ""
    voice: list[str] | None = None
    if args.voice:
        raw = Path(args.voice).read_text(encoding="utf-8")
        voice = [s.strip() for s in raw.split("\n\n") if s.strip()]

    try:
        book, paragraphs = ingest_docx(
            store,
            args.path,
            book_id=args.book,
            author=args.author or "",
            title=args.title,
            style_sheet=style,
            voice_samples=voice,
            audience=args.audience or "",
        )
    except Exception as exc:  # noqa: BLE001
        print(f"ingest failed: {exc}", file=sys.stderr)
        return 2
    chapters = sorted({(p.chapter_seq, p.chapter_title) for p in paragraphs if p.kind == "heading"})
    print(f"ingested {book.id}: {book.word_count:,} words, revision {book.revision}")
    print(f"  chapters detected: {len(chapters)} ({book.chapter_detection})")
    for seq, title in chapters[:8]:
        n = sum(1 for p in paragraphs if p.chapter_seq == seq and p.kind == "body")
        print(f"    {seq:>2}. {title}  [{n} paragraphs]")
    if len(chapters) > 8:
        print(f"    … {len(chapters) - 8} more")
    editable = sum(1 for p in paragraphs if p.editable)
    print(f"  editable paragraphs: {editable}/{len(paragraphs)}")
    revision = store.get_revision(book.id, book.revision)
    if revision and revision.number > 1:
        print(
            f"  changes vs v{revision.number - 1}: "
            f"{revision.changed} changed, {revision.added} added, {revision.removed} removed; "
            f"pending edits {revision.edits_reanchored} re-anchored, {revision.edits_stale} stale"
        )
    _print_warnings(book)
    return 0


def cmd_run(args) -> int:
    store = _store(args)
    book = store.get_book(args.book)
    if book is None:
        print(f"unknown book {args.book!r}", file=sys.stderr)
        return 2
    if any("tracked changes" in w.lower() for w in book.warnings) and not args.allow_revisions:
        print(
            "refusing to run: the source document already has tracked changes.\n"
            "Re-run against a clean base revision, or pass --allow-revisions.",
            file=sys.stderr,
        )
        return 2

    if args.live:
        from .agents.line_edit import LineEditor
        from .agents.llm import LLMConfigError

        try:
            resolved = config.resolve()
            editor = LineEditor(
                config.build_client(),
                model=args.model or resolved.model,
                max_tokens=resolved.max_tokens,
            )
        except LLMConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    else:
        from .agents.line_edit import StubLineEditor

        editor = StubLineEditor()

    try:
        run = run_line_edit(store, args.book, chapter_seq=args.chapter, editor=editor)
    except Exception as exc:  # noqa: BLE001 - surfaced to the operator
        print(f"run failed: {exc}", file=sys.stderr)
        return 1

    print(f"run {run.id}  ({run.mode}, model={run.model})")
    print(f"  proposed edits: {run.edit_count}   rejected proposals: {run.rejected_proposals}")
    if run.tokens_in or run.tokens_out:
        print(f"  tokens: {run.tokens_in:,} in / {run.tokens_out:,} out")
    if run.notes:
        print(f"  notes: {run.notes}")
    print(f"\nreview:  ed review {args.book}   (or `ed serve` and open the browser)")
    return 0


def cmd_review(args) -> int:
    store = _store(args)
    book = store.get_book(args.book)
    if book is None:
        print(f"unknown book {args.book!r}", file=sys.stderr)
        return 2
    print(f"{book.title}  ({book.id}, {book.word_count:,} words, revision {book.revision})")
    _print_warnings(book)
    runs = store.list_runs(book.id)
    if not runs:
        print("no runs yet")
        return 0
    for run in runs:
        if run.stage == "bible":
            print(
                f"  {run.id}  bible      {run.status:<8} {run.created_at}  "
                f"claims={run.edit_count}"
            )
            continue
        if run.stage == "copy":
            edits = store.list_edits(run_id=run.id)
            accepted = sum(1 for e in edits if e.status == "accepted")
            print(
                f"  {run.id}  copy       {run.status:<8} {run.created_at}  "
                f"edits={len(edits)} accepted={accepted}"
            )
            continue
        if run.stage == "ai":
            signals = store.list_ai_signals(run.book_id, run.id)
            print(
                f"  {run.id}  ai         {run.status:<8} {run.created_at}  "
                f"signals={len(signals)}"
            )
            continue
        if run.stage == "reader":
            fits = store.list_fits(run.book_id, run.id)
            print(
                f"  {run.id}  reader     {run.status:<8} {run.created_at}  "
                f"chapters={len(fits)}"
            )
            continue
        if run.stage == "facts":
            facts = store.list_facts(run.book_id, run.id)
            print(
                f"  {run.id}  facts      {run.status:<8} {run.created_at}  "
                f"claims={len(facts)}"
            )
            continue
        if run.stage == "continuity":
            flags = store.list_flags(run.book_id, run.id)
            print(
                f"  {run.id}  continuity {run.status:<8} {run.created_at}  "
                f"flags={len(flags)}"
            )
            continue
        if run.stage == "develop":
            queries = store.list_queries(run.book_id, run.id)
            print(
                f"  {run.id}  develop    {run.status:<8} {run.created_at}  "
                f"cards={run.edit_count} queries={len(queries)}"
            )
            continue
        edits = store.list_edits(run_id=run.id)
        acc = sum(1 for e in edits if e.status == "accepted")
        rej = sum(1 for e in edits if e.status == "rejected")
        print(
            f"  {run.id}  line_edit  {run.status:<8} {run.created_at}  "
            f"edits={len(edits)} accepted={acc} rejected={rej}"
        )
    return 0


def cmd_edits(args) -> int:
    store = _store(args)
    run_id = args.run
    if not run_id:
        runs = [r for r in store.list_runs(args.book) if r.stage == "line_edit"]
        if not runs:
            print("no line-edit runs", file=sys.stderr)
            return 2
        run_id = runs[0].id
    payload = review_payload(store, run_id)
    for item in payload["items"]:
        if args.status and item["status"] != args.status:
            continue
        print(f"[{item['status']:<8}] {item['id']}  {item['category']}")
        print(f"  - {item['original']}")
        print(f"  + {item['replacement']}")
        if item["rationale"]:
            print(f"  why: {item['rationale']}")
    counts = payload["counts"]
    print(
        f"\nproposed={counts['proposed']} accepted={counts['accepted']} "
        f"rejected={counts['rejected']} stale={counts['stale']}"
    )
    return 0


def cmd_decide(args, action: str) -> int:
    store = _store(args)
    try:
        edit = decide(store, args.edit_id, action, reason=args.reason or "")
    except KeyError:
        print(f"unknown edit {args.edit_id!r}", file=sys.stderr)
        return 2
    print(f"{edit.id} -> {edit.status}")
    return 0


def cmd_export(args) -> int:
    store = _store(args)
    book = store.get_book(args.book)
    if book is None:
        print(f"unknown book {args.book!r}", file=sys.stderr)
        return 2

    if args.accept_all:
        accepted = 0
        for e in store.list_edits(book_id=book.id, status="proposed"):
            decide(store, e.id, "accept", reason="bulk accept (CLI)", actor="operator")
            accepted += 1
        print(f"accepted {accepted} proposed edit(s) before export")

    out = Path(args.out) if args.out else _default_export_path(book.id)
    try:
        report, clean = export_book(store, book.id, out)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(f"tracked changes: {report.output_path}")
    print(f"  paragraphs changed: {report.paragraphs_changed}   edits applied: {report.edits_applied}")
    if clean:
        print(f"clean copy:      {clean}")
    for w in report.warnings:
        print(f"  ! {w}")
    return 0


def _default_export_path(book_id: str) -> Path:
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    return Path("exports") / f"{book_id}-{stamp}-tracked.docx"


def cmd_serve(args) -> int:
    import uvicorn

    dsn = str(args.db) if args.db else config.database_dsn()
    if not dsn.startswith(("postgres://", "postgresql://")):
        dsn = str(Path(dsn).expanduser().resolve())
    store = Store(dsn)
    print(f"database: {store.display_name}  ({store.display_path})", flush=True)
    print(f"config:   {config.settings_path()}", flush=True)
    print(f"open:     http://{args.host}:{args.port}/", flush=True)
    os.environ["EDITORIAL_DB"] = dsn
    uvicorn.run("editorial.api.app:app", host=args.host, port=args.port, log_level="info")
    return 0


def cmd_bible(args) -> int:
    store = _store(args)
    book = store.get_book(args.book)
    if book is None:
        print(f"unknown book {args.book!r}", file=sys.stderr)
        return 2

    if args.action == "show":
        payload = bible_payload(store, args.book)
        if not payload["generation"]:
            print("no story bible yet — run `ed bible build <book>`")
            return 0
        counts = payload["counts"]
        print(
            f"{book.title}: {counts['entities']} entities · {counts['claims']} claims · "
            f"{counts['contradictions']} contradiction(s)"
        )
        for dispute in payload["disputes"]:
            print(f"\n! {dispute['entity']} · {dispute['predicate']}")
            for claim in dispute["claims"]:
                print(
                    f"    [{claim['status']}] {claim['value']!r} "
                    f"(ch.{claim['chapter_seq']}, {claim['id']}) — “{claim['quote']}”"
                )
        print("\nentities:")
        for entity in payload["entities"]:
            aliases = f" (aka {', '.join(entity['aliases'])})" if entity["aliases"] else ""
            print(f"  {entity['name']}{aliases} [{entity['kind']}]")
            for claim in payload["claims"]:
                if claim["entity_id"] != entity["id"] or claim["status"] == "superseded":
                    continue
                mark = " !" if claim["status"] == "disputed" else ""
                print(f"    {claim['predicate']}: {claim['value']}{mark}")
        return 0

    if args.live:
        from .agents.archivist import Archivist
        from .agents.llm import LLMConfigError

        try:
            resolved = config.resolve()
            archivist = Archivist(
                config.build_client(), model=args.model or resolved.model, max_tokens=resolved.max_tokens
            )
        except LLMConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    else:
        from .agents.archivist import StubArchivist

        archivist = StubArchivist()

    try:
        run = build_bible(store, args.book, chapter_seq=args.chapter, archivist=archivist)
    except Exception as exc:  # noqa: BLE001
        print(f"bible build failed: {exc}", file=sys.stderr)
        return 1
    print(f"bible {run.id}  ({run.mode}, model={run.model})")
    print(f"  {run.notes}")
    return 0


def cmd_develop(args) -> int:
    store = _store(args)
    book = store.get_book(args.book)
    if book is None:
        print(f"unknown book {args.book!r}", file=sys.stderr)
        return 2

    if args.show:
        payload = dev_payload(store, args.book)
        if not payload["generation"]:
            print("no developmental read yet — run `ed develop <book>`")
            return 0
        counts = payload["counts"]
        print(
            f"{book.title}: {counts['chapters']} chapters · {counts['queries']} queries "
            f"({counts['accepted']} accepted, {counts['rejected']} rejected)"
        )
        print()
        if payload["letter"]:
            print(payload["letter"]["content"])
        for query in payload["queries"]:
            print(
                f"\n[{query['severity']}/{query['status']}] "
                f"{query['kind']} · ch.{query['chapter_seq']} · {query['id']}\n"
                f"  {query['issue']}\n  -> {query['suggestion']}"
            )
        return 0

    if args.live:
        from .agents.dev_edit import CardWriter, DevelopmentalEditor
        from .agents.llm import LLMConfigError

        try:
            resolved = config.resolve()
            client = config.build_client()
            writer = CardWriter(client, model=resolved.model, max_tokens=resolved.max_tokens)
            editor = DevelopmentalEditor(client, model=resolved.model, max_tokens=resolved.max_tokens)
        except LLMConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    else:
        from .agents.dev_edit import StubCardWriter, StubDevelopmentalEditor

        writer = StubCardWriter()
        editor = StubDevelopmentalEditor()

    try:
        run = develop_book(
            store, args.book, chapter_seq=args.chapter, writer=writer, editor=editor
        )
    except Exception as exc:  # noqa: BLE001
        print(f"developmental read failed: {exc}", file=sys.stderr)
        return 1
    print(f"develop {run.id}  ({run.mode}, model={run.model})")
    print(f"  {run.notes}")
    print(f"  letter: ed develop {args.book} --show")
    return 0


def cmd_continuity(args) -> int:
    store = _store(args)
    book = store.get_book(args.book)
    if book is None:
        print(f"unknown book {args.book!r}", file=sys.stderr)
        return 2

    if args.action == "show":
        payload = continuity_payload(store, args.book)
        if not payload["generation"]:
            print("no continuity report yet — run `ed continuity build <book>`")
            return 0
        counts = payload["counts"]
        print(
            f"{book.title}: {counts['flags']} flags · {counts['open']} open · "
            f"{counts['acknowledged']} acknowledged · {counts['dismissed']} dismissed"
        )
        for flag in payload["flags"]:
            print(
                f"\n[{flag['severity']}/{flag['status']}] {flag['subject']} · {flag['predicate']} "
                f"(ch.{flag['chapter_seq']}, {flag['id']})"
            )
            print(f"  bible: {flag['expected']!r}   passage: {flag['found']!r}")
            print(f"  \u201c{flag['quote']}\u201d")
        return 0

    if args.live:
        from .agents.continuity import ContinuityChecker
        from .agents.llm import LLMConfigError

        try:
            resolved = config.resolve()
            checker = ContinuityChecker(
                config.build_client(), model=resolved.model, max_tokens=resolved.max_tokens
            )
        except LLMConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    else:
        from .agents.continuity import StubContinuityChecker

        checker = StubContinuityChecker()

    try:
        run = check_continuity(store, args.book, chapter_seq=args.chapter, checker=checker)
    except Exception as exc:  # noqa: BLE001
        print(f"continuity check failed: {exc}", file=sys.stderr)
        return 1
    print(f"continuity {run.id}  ({run.mode}, model={run.model})")
    print(f"  {run.notes}")
    print(f"  report: ed continuity show {args.book}")
    return 0


def cmd_revisions(args) -> int:
    store = _store(args)
    book = store.get_book(args.book)
    if book is None:
        print(f"unknown book {args.book!r}", file=sys.stderr)
        return 2
    revisions = store.list_revisions(args.book)
    if not revisions:
        print("no revisions recorded")
        return 0
    print(f"{book.title}: revision {book.revision}")
    for rev in revisions:
        if rev.number == 1:
            summary = f"initial · {rev.word_count:,} words · {rev.paragraph_count} paragraphs"
        else:
            delta = rev.word_count - rev.words_before
            summary = (
                f"{rev.word_count:,} words ({delta:+,}) · "
                f"changed {rev.changed}, added {rev.added}, removed {rev.removed}"
            )
        print(f"  v{rev.number}  {rev.created_at}  {summary}")
        if args.show == rev.number:
            for sample in rev.samples:
                print(f"\n    [{sample.kind} · ch.{sample.chapter_seq}]")
                if sample.before:
                    print(f"      - {sample.before}")
                if sample.after:
                    print(f"      + {sample.after}")
            if rev.chapters_added:
                print(f"    chapters added: {', '.join(rev.chapters_added)}")
            if rev.chapters_removed:
                print(f"    chapters removed: {', '.join(rev.chapters_removed)}")
            if rev.edits_reanchored or rev.edits_stale:
                print(
                    f"    pending edits: {rev.edits_reanchored} re-anchored, "
                    f"{rev.edits_stale} stale"
                )
    return 0


def cmd_facts(args) -> int:
    store = _store(args)

    if args.action in ("support", "dispute", "unsupport"):
        try:
            fact = update_fact(
                store,
                args.fact_id,
                args.action,
                source=args.source or "",
                source_url=args.url or "",
                note=args.note or "",
            )
        except KeyError:
            print(f"unknown claim {args.fact_id!r}", file=sys.stderr)
            return 2
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(f"{fact.id} -> {fact.status}")
        return 0

    book = store.get_book(args.book)
    if book is None:
        print(f"unknown book {args.book!r}", file=sys.stderr)
        return 2

    if args.action == "show":
        payload = facts_payload(store, args.book)
        if not payload["generation"]:
            print("no fact ledger yet — run `ed facts build <book>`")
            return 0
        counts = payload["counts"]
        print(
            f"{book.title}: {counts['claims']} claims · {counts['unsupported']} unsupported · "
            f"{counts['supported']} supported · {counts['disputed']} disputed "
            f"({counts['unsupported_rate']:.0%} unsupported)"
        )
        for fact in payload["claims"]:
            print(
                f"\n[{fact['status']}/{fact['kind']}] {fact['id']} ch.{fact['chapter_seq']}\n"
                f"  {fact['statement']}\n  “{fact['quote']}”"
            )
            if fact["source"]:
                print(f"  source: {fact['source']}"
                      + (f" ({fact['source_url']})" if fact["source_url"] else ""))
        return 0

    if args.live:
        from .agents.facts import FactExtractor
        from .agents.llm import LLMConfigError

        try:
            resolved = config.resolve()
            extractor = FactExtractor(
                config.build_client(), model=resolved.model, max_tokens=resolved.max_tokens
            )
        except LLMConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    else:
        from .agents.facts import StubFactExtractor

        extractor = StubFactExtractor()

    try:
        run = extract_facts(store, args.book, chapter_seq=args.chapter, extractor=extractor)
    except Exception as exc:  # noqa: BLE001
        print(f"facts extraction failed: {exc}", file=sys.stderr)
        return 1
    print(f"facts {run.id}  ({run.mode}, model={run.model})")
    print(f"  {run.notes}")
    print(f"  ledger: ed facts show {args.book}")
    return 0


def cmd_reader(args) -> int:
    store = _store(args)
    book = store.get_book(args.book)
    if book is None:
        print(f"unknown book {args.book!r}", file=sys.stderr)
        return 2

    if args.show:
        from .reader_fit import reader_payload

        payload = reader_payload(store, args.book)
        if not payload["generation"]:
            print("no reader-fit report yet — run `ed reader <book>`")
            return 0
        avg = payload["averages"]
        print(
            f"{book.title}: {payload['counts']['chapters']} chapters · "
            f"engagement {avg['engagement']}/5 · clarity {avg['clarity']}/5 · "
            f"tension {avg['tension']}/5 · {payload['counts']['confusion']} confusion, "
            f"{payload['counts']['stop']} stop point(s)"
        )
        for fit in payload["fits"]:
            print(
                f"\nch.{fit['chapter_seq']} {fit['title']} — "
                f"engagement {fit['engagement']}, clarity {fit['clarity']}, "
                f"tension {fit['tension']}, impact {fit['emotional_impact']}, "
                f"hook {fit['hook']}"
            )
            print(f"  {fit['summary']}")
            for point in fit["points"]:
                print(f"  ! {point['kind']}: “{point['quote']}” — {point['why']}")
        return 0

    if args.live:
        from .agents.llm import LLMConfigError
        from .agents.reader_fit import ReaderFit

        try:
            resolved = config.resolve()
            measurer = ReaderFit(
                config.build_client(), model=resolved.model, max_tokens=resolved.max_tokens
            )
        except LLMConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2
    else:
        from .agents.reader_fit import StubReaderFit

        measurer = StubReaderFit()

    from .reader_fit import measure_reader_fit

    try:
        run = measure_reader_fit(store, args.book, chapter_seq=args.chapter, measurer=measurer)
    except Exception as exc:  # noqa: BLE001
        print(f"reader fit failed: {exc}", file=sys.stderr)
        return 1
    print(f"reader {run.id}  ({run.mode}, model={run.model})")
    print(f"  {run.notes}")
    print(f"  report: ed reader {args.book} --show")
    return 0


def cmd_ai(args) -> int:
    store = _store(args)
    book = store.get_book(args.book)
    if book is None:
        print(f"unknown book {args.book!r}", file=sys.stderr)
        return 2

    if args.show:
        payload = ai_payload(store, args.book)
        if not payload["generation"]:
            print("no AI-signal report yet — run `ed ai <book>`")
            return 0
        counts = payload["counts"]
        print(
            f"{book.title}: {counts['flagged']} of {counts['examined']} paragraphs flagged "
            f"({counts['rate']:.1%})"
        )
        print(f"  {payload['disclaimer']}")
        for signal in payload["signals"]:
            print(
                f"\n[{signal['score']}/100] ch.{signal['chapter_seq']} {signal['id']}\n"
                f"  {', '.join(signal['categories'])} | {', '.join(signal['matches'])[:200]}\n"
                f"  “{signal['quote'][:220]}”"
            )
        return 0

    try:
        run = analyze_ai_tells(store, args.book, chapter_seq=args.chapter)
    except Exception as exc:  # noqa: BLE001
        print(f"AI signal pass failed: {exc}", file=sys.stderr)
        return 1
    print(f"ai {run.id}  (heuristic)")
    print(f"  {run.notes}")
    print(f"  report: ed ai {args.book} --show")
    return 0


def cmd_report(args) -> int:
    store = _store(args)
    book = store.get_book(args.book)
    if book is None:
        print(f"unknown book {args.book!r}", file=sys.stderr)
        return 2

    fmt = args.format.lower()
    try:
        if args.out:
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            if fmt == "docx":
                render_docx(store, args.book, out)
            elif fmt == "md":
                out.write_text(render_markdown(store, args.book), encoding="utf-8")
            elif fmt == "csv":
                out.write_text(render_facts_csv(store, args.book), encoding="utf-8")
            else:
                raise ValueError("format must be docx, md, or csv")
            path = out
        else:
            path = write_report(store, args.book, Path("exports"), fmt)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    print(f"report: {path}")
    return 0


def cmd_copy(args) -> int:
    store = _store(args)
    book = store.get_book(args.book)
    if book is None:
        print(f"unknown book {args.book!r}", file=sys.stderr)
        return 2
    try:
        run = copyedit_book(store, args.book, chapter_seq=args.chapter)
    except Exception as exc:  # noqa: BLE001
        print(f"copy pass failed: {exc}", file=sys.stderr)
        return 1
    print(f"copy {run.id}  (rules)")
    print(f"  {run.notes}")
    print(f"  review: ed edits {args.book} --run {run.id}")
    return 0


def cmd_db(args) -> int:
    dsn = args.dsn or (getattr(args, "db", None) or config.database_dsn())
    if not is_postgres(dsn):
        path = Path(dsn).expanduser()
        store = Store(str(path))
        print(f"database ready: {store.display_path}")
        print(f"books: {len(store.list_books())}")
        return 0

    import time
    from urllib.parse import urlparse, urlunparse

    import psycopg
    from psycopg import sql

    parsed = urlparse(dsn)
    dbname = (parsed.path or "").lstrip("/") or "postgres"
    maintenance = urlunparse(parsed._replace(path="/postgres"))
    deadline = time.time() + max(1, args.wait)
    conn = None
    while conn is None:
        try:
            conn = psycopg.connect(maintenance, autocommit=True, connect_timeout=5)
        except psycopg.OperationalError as exc:
            if time.time() >= deadline:
                print(f"could not reach PostgreSQL: {exc}", file=sys.stderr)
                return 1
            time.sleep(1)

    try:
        exists = conn.execute(
            "SELECT 1 FROM pg_database WHERE datname=%s", (dbname,)
        ).fetchone()
        if not exists:
            try:
                conn.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(dbname)))
                print(f"created database {dbname}")
            except psycopg.Error as exc:
                print(
                    f"database {dbname!r} does not exist and could not be created: {exc}",
                    file=sys.stderr,
                )
                return 1
    finally:
        conn.close()

    store = Store(dsn)
    print(f"database ready: {store.display_path}")
    print(f"books: {len(store.list_books())}")
    return 0


def cmd_users(args) -> int:
    if args.action == "add":
        try:
            user, token = auth.create_user(args.email, args.role, store=_store(args))
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        print(f"created {user.email} ({user.role})")
        print(f"token (shown once): {token}")
        return 0

    if args.action == "list":
        users = auth.list_users(store=_store(args))
        if not users:
            print("no users")
            return 0
        for user in users:
            print(f"  {user.email:<32} {user.role:<7} {user.id}")
        return 0

    if args.action == "remove":
        if auth.delete_user(args.email, store=_store(args)):
            print(f"removed {args.email}")
            return 0
        print(f"unknown user {args.email!r}", file=sys.stderr)
        return 2

    return 2


def _print_config() -> None:
    view = config.public_settings()
    print(f"source:   {view['source']}")
    print(f"base url: {view['base_url'] or '-'}")
    print(f"model:    {view['model'] or '-'}")
    print(f"api key:  {view['api_key_hint'] or 'not set'}")
    print(f"max out:  {view['max_tokens']} tokens")
    env_names = [k for k, v in view["env"].items() if v]
    print("env vars: " + (", ".join(env_names) if env_names else "none"))
    print(f"file:     {view['path']}")
    db = view.get("database") or {}
    if db:
        print(
            f"database: {db.get('name', '-')}  ({db.get('dsn', '-')}) "
            f"[source: {db.get('source', '-')}]"
        )
    if view["missing"]:
        print(f"missing:  {', '.join(view['missing'])}")


def cmd_config(args) -> int:
    if args.action == "show":
        _print_config()
        return 0

    if args.action == "set":
        database_url = args.database_url
        if database_url == "__PROMPT__":
            import getpass

            database_url = getpass.getpass("Database URL (input hidden): ")
        config.update_settings(
            base_url=args.base_url,
            model=args.model,
            api_key=args.api_key,
            temperature=args.temperature,
            max_tokens=args.max_tokens,
            clear_api_key=args.clear_key,
            database_url=database_url,
            database_path=args.database_path,
            clear_database=args.clear_database,
        )
        print("saved.")
        _print_config()
        return 0

    if args.action == "test":
        from .agents.llm import LLMConfigError

        try:
            client = config.build_client(timeout=25.0)
        except LLMConfigError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        try:
            started = time.perf_counter()
            result = client.chat(
                system="You are a connectivity check.",
                user="Reply with the single word OK.",
                max_tokens=128,
                temperature=0.0,
            )
        except Exception as exc:  # noqa: BLE001
            print(f"provider test failed: {exc}", file=sys.stderr)
            return 1
        ms = round((time.perf_counter() - started) * 1000)
        print(f"ok · {ms} ms · {client.default_model} replied {result.text.strip()[:60]!r}")
        return 0

    return 2


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="ed", description="Editorial fleet")
    p.add_argument("--db", default=None, help="SQLite path or PostgreSQL URL (overrides config)")
    sub = p.add_subparsers(dest="cmd", required=True)

    ing = sub.add_parser("ingest", help="ingest a DOCX")
    ing.add_argument("path")
    ing.add_argument("--book", help="book id (default: slug of filename)")
    ing.add_argument("--author", default="")
    ing.add_argument("--title")
    ing.add_argument("--style", help="style sheet text file")
    ing.add_argument("--voice", help="voice samples file (blank-line separated)")
    ing.add_argument("--audience", default="", help="target reader, e.g. 'literary fiction readers'")
    ing.set_defaults(func=cmd_ingest)

    run = sub.add_parser("run", help="run the line-edit pass")
    run.add_argument("book")
    run.add_argument("--chapter", type=int, help="only this chapter_seq")
    run.add_argument("--live", action="store_true", help="use the configured model instead of the stub")
    run.add_argument("--model")
    run.add_argument("--allow-revisions", action="store_true")
    run.set_defaults(func=cmd_run)

    rev = sub.add_parser("review", help="list runs and decision counts")
    rev.add_argument("book")
    rev.set_defaults(func=cmd_review)

    eds = sub.add_parser("edits", help="show edits for a run")
    eds.add_argument("book")
    eds.add_argument("--run")
    eds.add_argument("--status", choices=["proposed", "accepted", "rejected", "stale"])
    eds.set_defaults(func=cmd_edits)

    acc = sub.add_parser("accept")
    acc.add_argument("edit_id")
    acc.add_argument("--reason", default="")
    acc.set_defaults(func=lambda a: cmd_decide(a, "accept"))

    rej = sub.add_parser("reject")
    rej.add_argument("edit_id")
    rej.add_argument("--reason", default="")
    rej.set_defaults(func=lambda a: cmd_decide(a, "reject"))

    exp = sub.add_parser("export", help="write tracked-changes DOCX from accepted edits")
    exp.add_argument("book")
    exp.add_argument("out", nargs="?")
    exp.add_argument("--accept-all", action="store_true", help="accept every proposed edit first")
    exp.set_defaults(func=cmd_export)

    srv = sub.add_parser("serve", help="run the review UI")
    srv.add_argument("--host", default="127.0.0.1")
    srv.add_argument("--port", type=int, default=8000)
    srv.set_defaults(func=cmd_serve)

    bib = sub.add_parser("bible", help="build or inspect the story bible")
    bsub = bib.add_subparsers(dest="action", required=True)
    bshow = bsub.add_parser("show")
    bshow.add_argument("book")
    bbuild = bsub.add_parser("build")
    bbuild.add_argument("book")
    bbuild.add_argument("--live", action="store_true")
    bbuild.add_argument("--model")
    bbuild.add_argument("--chapter", type=int)
    bib.set_defaults(func=cmd_bible)

    dev = sub.add_parser("develop", help="run the developmental read")
    dev.add_argument("book")
    dev.add_argument("--live", action="store_true")
    dev.add_argument("--chapter", type=int)
    dev.add_argument("--show", action="store_true", help="print the letter and queries")
    dev.set_defaults(func=cmd_develop)

    con = sub.add_parser("continuity", help="check prose against the story bible")
    csub2 = con.add_subparsers(dest="action", required=True)
    cbuild = csub2.add_parser("build")
    cbuild.add_argument("book")
    cbuild.add_argument("--live", action="store_true")
    cbuild.add_argument("--chapter", type=int)
    cshow = csub2.add_parser("show")
    cshow.add_argument("book")
    con.set_defaults(func=cmd_continuity)

    rev = sub.add_parser("revisions", help="list manuscript revisions")
    rev.add_argument("book")
    rev.add_argument("--show", type=int, help="show change samples for this revision number")
    rev.set_defaults(func=cmd_revisions)

    rdr = sub.add_parser("reader", help="score chapters as a target reader")
    rdr.add_argument("book")
    rdr.add_argument("--live", action="store_true")
    rdr.add_argument("--chapter", type=int)
    rdr.add_argument("--show", action="store_true")
    rdr.set_defaults(func=cmd_reader)

    fct = sub.add_parser("facts", help="non-fiction claims ledger")
    fsub = fct.add_subparsers(dest="action", required=True)
    fbuild = fsub.add_parser("build")
    fbuild.add_argument("book")
    fbuild.add_argument("--live", action="store_true")
    fbuild.add_argument("--chapter", type=int)
    fshow = fsub.add_parser("show")
    fshow.add_argument("book")
    fsup = fsub.add_parser("support")
    fsup.add_argument("fact_id")
    fsup.add_argument("--source", required=True)
    fsup.add_argument("--url", default="")
    fdisp = fsub.add_parser("dispute")
    fdisp.add_argument("fact_id")
    fdisp.add_argument("--note", default="")
    funsup = fsub.add_parser("unsupport")
    funsup.add_argument("fact_id")
    fct.set_defaults(func=cmd_facts, book=None, fact_id=None, source=None, url=None,
                     note=None, chapter=None, live=False)

    ais = sub.add_parser("ai", help="heuristic signals of LLM-style prose")
    ais.add_argument("book")
    ais.add_argument("--chapter", type=int)
    ais.add_argument("--show", action="store_true")
    ais.set_defaults(func=cmd_ai)

    rpt = sub.add_parser("report", help="export the editorial report packet")
    rpt.add_argument("book")
    rpt.add_argument("--format", default="docx", choices=["docx", "md", "csv"])
    rpt.add_argument("--out")
    rpt.set_defaults(func=cmd_report)

    cp = sub.add_parser("copy", help="deterministic copy edit (mechanics)")
    cp.add_argument("book")
    cp.add_argument("--chapter", type=int)
    cp.set_defaults(func=cmd_copy)

    usr = sub.add_parser("users", help="manage API users and roles")
    usub = usr.add_subparsers(dest="action", required=True)
    uadd = usub.add_parser("add")
    uadd.add_argument("--email", required=True)
    uadd.add_argument("--role", default="editor", choices=["viewer", "editor", "admin"])
    usub.add_parser("list")
    urm = usub.add_parser("remove")
    urm.add_argument("--email", required=True)
    usr.set_defaults(func=cmd_users)

    dbp = sub.add_parser("db", help="create the database and schema")
    dbsub = dbp.add_subparsers(dest="action", required=True)
    dinit = dbsub.add_parser("init")
    dinit.add_argument("--dsn", help="override the configured database")
    dinit.add_argument("--wait", type=int, default=60, help="seconds to wait for PostgreSQL")
    dbp.set_defaults(func=cmd_db)

    cfg = sub.add_parser("config", help="model provider settings")
    csub = cfg.add_subparsers(dest="action", required=True)
    csub.add_parser("show", help="show resolved provider settings")
    cset = csub.add_parser("set", help="save provider settings")
    cset.add_argument("--base-url")
    cset.add_argument("--model")
    cset.add_argument("--api-key")
    cset.add_argument("--temperature", type=float)
    cset.add_argument("--max-tokens", type=int)
    cset.add_argument(
        "--database-url",
        nargs="?",
        const="__PROMPT__",
        help="PostgreSQL URL; omit the value to be prompted with hidden input",
    )
    cset.add_argument("--database-path", help="SQLite file path")
    cset.add_argument("--clear-database", action="store_true")
    cset.add_argument("--clear-key", action="store_true")
    csub.add_parser("test", help="make a tiny request to the provider")
    cfg.set_defaults(func=cmd_config)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
