"""Durable jobs and a single local worker.

Endpoints enqueue a job and return immediately. One worker processes jobs in
creation order. A job that was queued when the server stopped is picked up on
restart; a job that was running is retried (up to three attempts), with the
services' own idempotency (pending edits are skipped, generations are replaced).
"""

from __future__ import annotations

import os
import threading
import time

from . import config
from .agents.archivist import Archivist, StubArchivist
from .agents.continuity import ContinuityChecker, StubContinuityChecker
from .agents.dev_edit import (
    CardWriter,
    DevelopmentalEditor,
    StubCardWriter,
    StubDevelopmentalEditor,
)
from .agents.facts import FactExtractor, StubFactExtractor
from .agents.line_edit import LineEditor, StubLineEditor
from .agents.reader_fit import ReaderFit, StubReaderFit
from .ai_tells import analyze_ai_tells
from .bible import build_bible
from .continuity import check_continuity
from .copyedit import copyedit_book
from .develop import develop_book
from .facts import extract_facts
from .models import Job, Run, utcnow
from .pipeline import run_line_edit
from .reader_fit import measure_reader_fit
from .storage import Store

MAX_ATTEMPTS = 3


def enqueue(store: Store, run: Run, kind: str, params: dict) -> Job:
    job = Job(book_id=run.book_id, run_id=run.id, kind=kind, params=params or {})
    store.save_job(job)
    return job


def execute(store: Store, job: Job) -> None:
    run = store.get_run(job.run_id)
    if run is None:
        raise KeyError(f"run {job.run_id!r} disappeared")

    params = job.params or {}
    live = bool(params.get("live"))
    chapter = params.get("chapter")
    kind = job.kind

    client = None
    model = params.get("model")
    max_tokens = 8000
    if live and kind not in ("ai", "copy"):
        resolved = config.resolve()
        client = config.build_client()
        model = model or resolved.model
        max_tokens = resolved.max_tokens

    if kind == "line_edit":
        editor = (
            LineEditor(client, model=model, max_tokens=max_tokens)
            if live
            else StubLineEditor()
        )
        run_line_edit(store, job.book_id, chapter_seq=chapter, editor=editor, run=run)
    elif kind == "bible":
        archivist = (
            Archivist(client, model=model, max_tokens=max_tokens)
            if live
            else StubArchivist()
        )
        build_bible(store, job.book_id, chapter_seq=chapter, archivist=archivist, run=run)
    elif kind == "develop":
        if live:
            writer = CardWriter(client, model=model, max_tokens=max_tokens)
            editor = DevelopmentalEditor(client, model=model, max_tokens=max_tokens)
        else:
            writer = StubCardWriter()
            editor = StubDevelopmentalEditor()
        develop_book(
            store, job.book_id, chapter_seq=chapter, writer=writer, editor=editor, run=run
        )
    elif kind == "continuity":
        checker = (
            ContinuityChecker(client, model=model, max_tokens=max_tokens)
            if live
            else StubContinuityChecker()
        )
        check_continuity(store, job.book_id, chapter_seq=chapter, checker=checker, run=run)
    elif kind == "reader":
        measurer = (
            ReaderFit(client, model=model, max_tokens=max_tokens)
            if live
            else StubReaderFit()
        )
        measure_reader_fit(store, job.book_id, chapter_seq=chapter, measurer=measurer, run=run)
    elif kind == "facts":
        extractor = (
            FactExtractor(client, model=model, max_tokens=max_tokens)
            if live
            else StubFactExtractor()
        )
        extract_facts(store, job.book_id, chapter_seq=chapter, extractor=extractor, run=run)
    elif kind == "ai":
        analyze_ai_tells(store, job.book_id, chapter_seq=chapter, run=run)
    elif kind == "copy":
        copyedit_book(store, job.book_id, chapter_seq=chapter, run=run)
    else:
        raise ValueError(f"unknown job kind {kind!r}")


class JobWorker:
    def __init__(self, db_path: str | None = None):
        from .config import database_dsn

        self.db_path = db_path or database_dsn()
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._loop, name="editorial-worker", daemon=True)

    def start(self) -> None:
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.thread.join(timeout=2)

    def _loop(self) -> None:
        store = Store(self.db_path)
        while not self._stop.is_set():
            job = store.claim_next_job()
            if job is None:
                self._stop.wait(0.2)
                continue
            try:
                execute(store, job)
                store.finish_job(job.id, "done")
            except Exception as exc:  # noqa: BLE001
                store.finish_job(job.id, "failed", str(exc))
                run = store.get_run(job.run_id)
                if run is not None and run.status in ("queued", "running"):
                    run.status = "failed"
                    run.error = str(exc)[:2000]
                    run.finished_at = utcnow()
                    store.save_run(run)


def recover_jobs(store: Store) -> int:
    """Requeue interrupted jobs; give up after MAX_ATTEMPTS."""
    recovered = 0
    for job in store.list_jobs(status="running"):
        run = store.get_run(job.run_id)
        if job.attempts < MAX_ATTEMPTS:
            store.requeue_job(job.id)
            if run is not None and run.status in ("queued", "running"):
                run.status = "queued"
                run.error = ""
                store.save_run(run)
            recovered += 1
        else:
            store.finish_job(job.id, "failed", "interrupted too many times")
            if run is not None and run.status in ("queued", "running"):
                run.status = "failed"
                run.error = "interrupted too many times; start a new run"
                run.finished_at = utcnow()
                store.save_run(run)
    return recovered
