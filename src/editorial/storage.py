"""Persistence: SQLite locally, PostgreSQL for deployment.

Key columns for queries, full model JSON in `payload`. The database adapter
handles placeholders and connections; migrations are idempotent DDL.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable, TypeVar

from pydantic import BaseModel

from .db import Database
from .models import (
    Book,
    Claim,
    ContinuityFlag,
    Decision,
    DevQuery,
    Edit,
    Entity,
    AiScan,
    AiSignal,
    Checkpoint,
    FactClaim,
    Job,
    Paragraph,
    Revision,
    Run,
    Scene,
    User,
)

T = TypeVar("T", bound=BaseModel)

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id TEXT PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  role TEXT NOT NULL,
  token_hash TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email ON users(email);
CREATE TABLE IF NOT EXISTS checkpoints (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  stage TEXT NOT NULL,
  unit TEXT NOT NULL,
  created_at TEXT NOT NULL,
  UNIQUE(run_id, stage, unit)
);
CREATE INDEX IF NOT EXISTS idx_checkpoints_run ON checkpoints(run_id, stage);
CREATE TABLE IF NOT EXISTS schema_migrations (
  version INTEGER PRIMARY KEY,
  applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS books (
  id TEXT PRIMARY KEY,
  payload TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS paragraphs (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  revision INTEGER NOT NULL,
  active INTEGER NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_para_book ON paragraphs(book_id, revision, active);
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  status TEXT NOT NULL,
  payload TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_book ON runs(book_id, created_at);
CREATE TABLE IF NOT EXISTS edits (
  id TEXT PRIMARY KEY,
  run_id TEXT NOT NULL,
  book_id TEXT NOT NULL,
  paragraph_id TEXT NOT NULL,
  status TEXT NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_edits_run ON edits(run_id, status);
CREATE TABLE IF NOT EXISTS entities (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  generation TEXT NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_entities_gen ON entities(book_id, generation);
CREATE TABLE IF NOT EXISTS claims (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  generation TEXT NOT NULL,
  status TEXT NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_claims_gen ON claims(book_id, generation, status);
CREATE TABLE IF NOT EXISTS chapter_cards (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  generation TEXT NOT NULL,
  chapter_seq INTEGER NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_cards_gen ON chapter_cards(book_id, generation, chapter_seq);
CREATE TABLE IF NOT EXISTS dev_queries (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  generation TEXT NOT NULL,
  status TEXT NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_devq_gen ON dev_queries(book_id, generation, status);
CREATE TABLE IF NOT EXISTS letters (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  generation TEXT NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_letters_gen ON letters(book_id, generation);
CREATE TABLE IF NOT EXISTS continuity_flags (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  generation TEXT NOT NULL,
  status TEXT NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_flags_gen ON continuity_flags(book_id, generation, status);
CREATE TABLE IF NOT EXISTS revisions (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  number INTEGER NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_revisions_book ON revisions(book_id, number);
CREATE TABLE IF NOT EXISTS reader_fits (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  generation TEXT NOT NULL,
  chapter_seq INTEGER NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_fits_gen ON reader_fits(book_id, generation, chapter_seq);
CREATE TABLE IF NOT EXISTS fact_claims (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  generation TEXT NOT NULL,
  status TEXT NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_facts_gen ON fact_claims(book_id, generation, status);
CREATE TABLE IF NOT EXISTS ai_signals (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  generation TEXT NOT NULL,
  chapter_seq INTEGER NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_ai_gen ON ai_signals(book_id, generation, chapter_seq);
CREATE TABLE IF NOT EXISTS ai_scans (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  generation TEXT NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_aiscan_gen ON ai_scans(book_id, generation);
CREATE TABLE IF NOT EXISTS scenes (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  revision INTEGER NOT NULL,
  payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_scenes_rev ON scenes(book_id, revision);
CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  book_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  kind TEXT NOT NULL,
  status TEXT NOT NULL,
  attempts INTEGER NOT NULL,
  payload TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_jobs_status ON jobs(status, created_at);
CREATE INDEX IF NOT EXISTS idx_jobs_book ON jobs(book_id, status);
CREATE TABLE IF NOT EXISTS decisions (
  id TEXT PRIMARY KEY,
  edit_id TEXT NOT NULL,
  run_id TEXT NOT NULL,
  payload TEXT NOT NULL,
  created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_dec_edit ON decisions(edit_id);
"""


_INIT_LOCK = threading.Lock()
_INITIALIZED: set[str] = set()


class Store:
    def __init__(self, dsn: str | Path = "editorial.db"):
        self.dsn = str(dsn)
        self.db = Database(self.dsn)
        self.path = self.db.path or self.dsn
        self.display_name, self.display_path = self.db.describe()
        with _INIT_LOCK:
            if self.dsn not in _INITIALIZED:
                self.db.init_sqlite()
                self.db.script(SCHEMA)
                self.db.execute(
                    "INSERT INTO schema_migrations(version, applied_at) VALUES (?,?) "
                    "ON CONFLICT(version) DO NOTHING",
                    (1, datetime.now(timezone.utc).isoformat(timespec="seconds")),
                )
                _INITIALIZED.add(self.dsn)

    @staticmethod
    def _upsert(table: str, columns: list[str]) -> str:
        cols = ", ".join(columns)
        placeholders = ", ".join("?" for _ in columns)
        updates = ", ".join(f"{c}=excluded.{c}" for c in columns if c != "id")
        return f"INSERT INTO {table} ({cols}) VALUES ({placeholders}) ON CONFLICT(id) DO UPDATE SET {updates}"

    # -- books ------------------------------------------------------------
    def save_book(self, book: Book) -> Book:
        with self.db.transaction() as c:
            c.execute(
                "INSERT INTO books(id, payload, created_at) VALUES (?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET payload=excluded.payload",
                (book.id, book.model_dump_json(), book.created_at),
            )
        return book

    def get_book(self, book_id: str) -> Book | None:
        with self.db.transaction() as c:
            row = c.execute("SELECT payload FROM books WHERE id=?", (book_id,)).fetchone()
        return Book.model_validate_json(row["payload"]) if row else None

    def list_books(self) -> list[Book]:
        with self.db.transaction() as c:
            rows = c.execute("SELECT payload FROM books ORDER BY created_at DESC").fetchall()
        return [Book.model_validate_json(r["payload"]) for r in rows]

    # -- paragraphs -------------------------------------------------------
    def add_paragraphs(self, paragraphs: Iterable[Paragraph]) -> None:
        with self.db.transaction() as c:
            c.executemany(
                self._upsert("paragraphs", ['id', 'book_id', 'revision', 'active', 'payload']),
                [
                    (p.id, p.book_id, p.revision, int(p.active), p.model_dump_json())
                    for p in paragraphs
                ],
            )

    def set_paragraphs_active(self, book_id: str, revision: int, active: bool) -> None:
        with self.db.transaction() as c:
            c.execute(
                "UPDATE paragraphs SET active=? WHERE book_id=? AND revision=?",
                (int(active), book_id, revision),
            )

    def list_paragraphs(self, book_id: str, revision: int | None = None) -> list[Paragraph]:
        q = "SELECT payload FROM paragraphs WHERE book_id=?"
        args: list[object] = [book_id]
        if revision is None:
            q += " AND active=1"
        else:
            q += " AND revision=?"
            args.append(revision)
        q += " ORDER BY revision DESC, book_id, id"
        with self.db.transaction() as c:
            rows = c.execute(q, args).fetchall()
        paras = [Paragraph.model_validate_json(r["payload"]) for r in rows]
        # document order is authoritative; ids are not ordered
        return sorted(paras, key=lambda p: p.docx_index)

    def get_paragraph(self, paragraph_id: str) -> Paragraph | None:
        with self.db.transaction() as c:
            row = c.execute("SELECT payload FROM paragraphs WHERE id=?", (paragraph_id,)).fetchone()
        return Paragraph.model_validate_json(row["payload"]) if row else None

    # -- runs -------------------------------------------------------------
    def save_run(self, run: Run) -> Run:
        with self.db.transaction() as c:
            c.execute(
                "INSERT INTO runs(id, book_id, status, payload, created_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET status=excluded.status, payload=excluded.payload",
                (run.id, run.book_id, run.status, run.model_dump_json(), run.created_at),
            )
        return run

    def get_run(self, run_id: str) -> Run | None:
        with self.db.transaction() as c:
            row = c.execute("SELECT payload FROM runs WHERE id=?", (run_id,)).fetchone()
        return Run.model_validate_json(row["payload"]) if row else None

    def list_runs(self, book_id: str) -> list[Run]:
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT payload FROM runs WHERE book_id=? ORDER BY created_at DESC", (book_id,)
            ).fetchall()
        return [Run.model_validate_json(r["payload"]) for r in rows]

    # -- edits ------------------------------------------------------------
    def save_edits(self, edits: Iterable[Edit]) -> None:
        with self.db.transaction() as c:
            c.executemany(
                self._upsert("edits", ['id', 'run_id', 'book_id', 'paragraph_id', 'status', 'payload']),
                [
                    (e.id, e.run_id, e.book_id, e.paragraph_id, e.status, e.model_dump_json())
                    for e in edits
                ],
            )

    def get_edit(self, edit_id: str) -> Edit | None:
        with self.db.transaction() as c:
            row = c.execute("SELECT payload FROM edits WHERE id=?", (edit_id,)).fetchone()
        return Edit.model_validate_json(row["payload"]) if row else None

    def list_edits(
        self, run_id: str | None = None, book_id: str | None = None, status: str | None = None
    ) -> list[Edit]:
        clauses, args = [], []
        if run_id:
            clauses.append("run_id=?")
            args.append(run_id)
        if book_id:
            clauses.append("book_id=?")
            args.append(book_id)
        if status:
            clauses.append("status=?")
            args.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.transaction() as c:
            rows = c.execute(f"SELECT payload FROM edits {where}", args).fetchall()
        return [Edit.model_validate_json(r["payload"]) for r in rows]

    def set_edit_status(self, edit_id: str, status: str, reason: str = "") -> Edit:
        edit = self.get_edit(edit_id)
        if edit is None:
            raise KeyError(edit_id)
        edit.status = status  # type: ignore[assignment]
        edit.status_reason = reason
        self.save_edits([edit])
        return edit

    # -- revisions ----------------------------------------------------------
    def save_revision(self, revision: Revision) -> Revision:
        with self.db.transaction() as c:
            c.execute(
                self._upsert("revisions", ['id', 'book_id', 'number', 'payload']),
                (revision.id, revision.book_id, revision.number, revision.model_dump_json()),
            )
        return revision

    def list_revisions(self, book_id: str) -> list[Revision]:
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT payload FROM revisions WHERE book_id=? ORDER BY number", (book_id,)
            ).fetchall()
        return [Revision.model_validate_json(r["payload"]) for r in rows]

    def get_revision(self, book_id: str, number: int) -> Revision | None:
        with self.db.transaction() as c:
            row = c.execute(
                "SELECT payload FROM revisions WHERE book_id=? AND number=?",
                (book_id, number),
            ).fetchone()
        return Revision.model_validate_json(row["payload"]) if row else None

    # -- users --------------------------------------------------------------
    def save_user(self, user: User) -> None:
        with self.db.transaction() as c:
            c.execute(
                "INSERT INTO users(id, email, role, token_hash, created_at) VALUES (?,?,?,?,?) "
                "ON CONFLICT(id) DO UPDATE SET email=excluded.email, role=excluded.role, "
                "token_hash=excluded.token_hash",
                (user.id, user.email, user.role, user.token_hash, user.created_at),
            )

    def list_users(self) -> list[User]:
        rows = self.db.query(
            "SELECT id, email, role, token_hash, created_at FROM users ORDER BY email"
        )
        return [User.model_validate(dict(r)) for r in rows]

    def get_user_by_email(self, email: str) -> User | None:
        row = self.db.one(
            "SELECT id, email, role, token_hash, created_at FROM users WHERE email=?",
            (email,),
        )
        return User.model_validate(dict(row)) if row else None

    def delete_user(self, email: str) -> bool:
        with self.db.transaction() as c:
            cursor = c.execute("DELETE FROM users WHERE email=?", (email,))
            return bool(cursor.rowcount)

    # -- checkpoints --------------------------------------------------------
    def mark_checkpoint(self, run_id: str, stage: str, unit: str) -> None:
        import hashlib

        key = hashlib.sha256(f"{run_id}|{stage}|{unit}".encode()).hexdigest()[:24]
        self.db.execute(
            "INSERT INTO checkpoints(id, run_id, stage, unit, created_at) VALUES (?,?,?,?,?) "
            "ON CONFLICT(id) DO NOTHING",
            (f"cp_{key}", run_id, stage, unit, datetime.now(timezone.utc).isoformat(timespec="seconds")),
        )

    def list_checkpoints(self, run_id: str, stage: str) -> set[str]:
        rows = self.db.query(
            "SELECT unit FROM checkpoints WHERE run_id=? AND stage=?", (run_id, stage)
        )
        return {r["unit"] for r in rows}

    def _delete_ids(self, table: str, ids: list[str]) -> None:
        if not ids:
            return
        with self.db.transaction() as c:
            for item in ids:
                c.execute(f"DELETE FROM {table} WHERE id=?", (item,))

    def delete_card(self, book_id: str, generation: str, chapter_seq: int) -> None:
        self.db.execute(
            "DELETE FROM chapter_cards WHERE book_id=? AND generation=? AND chapter_seq=?",
            (book_id, generation, chapter_seq),
        )

    def delete_dev_outputs(self, book_id: str, generation: str) -> None:
        with self.db.transaction() as c:
            c.execute(
                "DELETE FROM dev_queries WHERE book_id=? AND generation=?", (book_id, generation)
            )
            c.execute(
                "DELETE FROM letters WHERE book_id=? AND generation=?", (book_id, generation)
            )

    def delete_claims_for_chapters(
        self, book_id: str, generation: str, chapters: set[int]
    ) -> None:
        claims = self.list_claims(book_id, generation)
        self._delete_ids("claims", [c.id for c in claims if c.chapter_seq in chapters])

    def delete_flags_for_chapters(
        self, book_id: str, generation: str, chapters: set[int]
    ) -> None:
        flags = self.list_flags(book_id, generation)
        self._delete_ids("continuity_flags", [f.id for f in flags if f.chapter_seq in chapters])

    def delete_fit(self, book_id: str, generation: str, chapter_seq: int) -> None:
        self.db.execute(
            "DELETE FROM reader_fits WHERE book_id=? AND generation=? AND chapter_seq=?",
            (book_id, generation, chapter_seq),
        )

    def delete_facts_for_chapters(
        self, book_id: str, generation: str, chapters: set[int]
    ) -> None:
        facts = self.list_facts(book_id, generation)
        self._delete_ids("fact_claims", [f.id for f in facts if f.chapter_seq in chapters])

    # -- jobs ---------------------------------------------------------------
    def save_job(self, job: Job) -> Job:
        with self.db.transaction() as c:
            c.execute(
                self._upsert("jobs", ['id', 'book_id', 'run_id', 'kind', 'status', 'attempts', 'payload', 'created_at']),
                (
                    job.id,
                    job.book_id,
                    job.run_id,
                    job.kind,
                    job.status,
                    job.attempts,
                    job.model_dump_json(),
                    job.created_at,
                ),
            )
        return job

    def get_job(self, job_id: str) -> Job | None:
        with self.db.transaction() as c:
            row = c.execute("SELECT payload FROM jobs WHERE id=?", (job_id,)).fetchone()
        return Job.model_validate_json(row["payload"]) if row else None

    def list_jobs(self, book_id: str | None = None, status: str | None = None) -> list[Job]:
        clauses, args = [], []
        if book_id:
            clauses.append("book_id=?")
            args.append(book_id)
        if status:
            clauses.append("status=?")
            args.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        with self.db.transaction() as c:
            rows = c.execute(
                f"SELECT payload FROM jobs {where} ORDER BY created_at", args
            ).fetchall()
        return [Job.model_validate_json(r["payload"]) for r in rows]

    def claim_next_job(self) -> Job | None:
        with self.db.transaction() as c:
            row = c.execute(
                "SELECT payload FROM jobs WHERE status='queued' ORDER BY created_at LIMIT 1"
            ).fetchone()
            if row is None:
                return None
            job = Job.model_validate_json(row["payload"])
            job.status = "running"
            job.attempts += 1
            job.started_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
            c.execute(
                "UPDATE jobs SET status=?, attempts=?, payload=? WHERE id=? AND status='queued'",
                (job.status, job.attempts, job.model_dump_json(), job.id),
            )
        return job

    def finish_job(self, job_id: str, status: str, error: str = "") -> None:
        job = self.get_job(job_id)
        if job is None:
            return
        job.status = status  # type: ignore[assignment]
        job.error = error[:2000]
        job.finished_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.save_job(job)

    def requeue_job(self, job_id: str) -> None:
        job = self.get_job(job_id)
        if job is None:
            return
        job.status = "queued"
        job.started_at = ""
        job.error = ""
        self.save_job(job)

    def active_run_ids(self) -> set[str]:
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT run_id FROM jobs WHERE status IN ('queued','running')"
            ).fetchall()
        return {r["run_id"] for r in rows}

    # -- scenes -------------------------------------------------------------
    def save_scenes(self, scenes: Iterable[Scene]) -> None:
        with self.db.transaction() as c:
            c.executemany(
                self._upsert("scenes", ['id', 'book_id', 'revision', 'payload']),
                [(s.id, s.book_id, s.revision, s.model_dump_json()) for s in scenes],
            )

    def list_scenes(self, book_id: str, revision: int | None = None) -> list[Scene]:
        q = "SELECT payload FROM scenes WHERE book_id=?"
        args: list[object] = [book_id]
        if revision is not None:
            q += " AND revision=?"
            args.append(revision)
        q += " ORDER BY id"
        with self.db.transaction() as c:
            rows = c.execute(q, args).fetchall()
        scenes = [Scene.model_validate_json(r["payload"]) for r in rows]
        return sorted(scenes, key=lambda sc: (sc.chapter_seq, sc.seq))

    # -- story bible ------------------------------------------------------
    def save_entities(self, entities: Iterable[Entity]) -> None:
        with self.db.transaction() as c:
            c.executemany(
                self._upsert("entities", ['id', 'book_id', 'generation', 'payload']),
                [(e.id, e.book_id, e.generation, e.model_dump_json()) for e in entities],
            )

    def list_entities(self, book_id: str, generation: str) -> list[Entity]:
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT payload FROM entities WHERE book_id=? AND generation=? ORDER BY id",
                (book_id, generation),
            ).fetchall()
        return [Entity.model_validate_json(r["payload"]) for r in rows]

    def save_claims(self, claims: Iterable[Claim]) -> None:
        with self.db.transaction() as c:
            c.executemany(
                self._upsert("claims", ['id', 'book_id', 'generation', 'status', 'payload']),
                [(c_.id, c_.book_id, c_.generation, c_.status, c_.model_dump_json()) for c_ in claims],
            )

    def delete_generation(self, book_id: str, generation: str) -> None:
        with self.db.transaction() as c:
            c.execute(
                "DELETE FROM entities WHERE book_id=? AND generation=?", (book_id, generation)
            )
            c.execute(
                "DELETE FROM claims WHERE book_id=? AND generation=?", (book_id, generation)
            )

    def get_claim(self, claim_id: str) -> Claim | None:
        with self.db.transaction() as c:
            row = c.execute("SELECT payload FROM claims WHERE id=?", (claim_id,)).fetchone()
        return Claim.model_validate_json(row["payload"]) if row else None

    def list_claims(
        self, book_id: str, generation: str, status: str | None = None
    ) -> list[Claim]:
        q = "SELECT payload FROM claims WHERE book_id=? AND generation=?"
        args: list[object] = [book_id, generation]
        if status:
            q += " AND status=?"
            args.append(status)
        q += " ORDER BY id"
        with self.db.transaction() as c:
            rows = c.execute(q, args).fetchall()
        return [Claim.model_validate_json(r["payload"]) for r in rows]

    # -- developmental read -------------------------------------------------
    def save_cards(self, cards: Iterable) -> None:
        with self.db.transaction() as c:
            c.executemany(
                self._upsert("chapter_cards", ['id', 'book_id', 'generation', 'chapter_seq', 'payload']),
                [(x.id, x.book_id, x.generation, x.chapter_seq, x.model_dump_json()) for x in cards],
            )

    def list_cards(self, book_id: str, generation: str) -> list:
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT payload FROM chapter_cards WHERE book_id=? AND generation=? "
                "ORDER BY chapter_seq",
                (book_id, generation),
            ).fetchall()
        from .models import ChapterCard

        return [ChapterCard.model_validate_json(r["payload"]) for r in rows]

    def save_queries(self, queries: Iterable[DevQuery]) -> None:
        with self.db.transaction() as c:
            c.executemany(
                self._upsert("dev_queries", ['id', 'book_id', 'generation', 'status', 'payload']),
                [
                    (q.id, q.book_id, q.generation, q.status, q.model_dump_json())
                    for q in queries
                ],
            )

    def get_query(self, query_id: str) -> DevQuery | None:
        with self.db.transaction() as c:
            row = c.execute("SELECT payload FROM dev_queries WHERE id=?", (query_id,)).fetchone()
        return DevQuery.model_validate_json(row["payload"]) if row else None

    def list_queries(self, book_id: str, generation: str) -> list[DevQuery]:
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT payload FROM dev_queries WHERE book_id=? AND generation=? ORDER BY id",
                (book_id, generation),
            ).fetchall()
        return [DevQuery.model_validate_json(r["payload"]) for r in rows]

    def save_letter(self, letter) -> None:
        with self.db.transaction() as c:
            c.execute(
                self._upsert("letters", ['id', 'book_id', 'generation', 'payload']),
                (letter.id, letter.book_id, letter.generation, letter.model_dump_json()),
            )

    def get_letter(self, book_id: str, generation: str):
        with self.db.transaction() as c:
            row = c.execute(
                "SELECT payload FROM letters WHERE book_id=? AND generation=?",
                (book_id, generation),
            ).fetchone()
        if not row:
            return None
        from .models import EditorialLetter

        return EditorialLetter.model_validate_json(row["payload"])

    def delete_dev_generation(self, book_id: str, generation: str) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM chapter_cards WHERE book_id=? AND generation=?", (book_id, generation))
            c.execute("DELETE FROM dev_queries WHERE book_id=? AND generation=?", (book_id, generation))
            c.execute("DELETE FROM letters WHERE book_id=? AND generation=?", (book_id, generation))

    # -- continuity ---------------------------------------------------------
    def save_flags(self, flags: Iterable[ContinuityFlag]) -> None:
        with self.db.transaction() as c:
            c.executemany(
                self._upsert("continuity_flags", ['id', 'book_id', 'generation', 'status', 'payload']),
                [(f.id, f.book_id, f.generation, f.status, f.model_dump_json()) for f in flags],
            )

    def get_flag(self, flag_id: str) -> ContinuityFlag | None:
        with self.db.transaction() as c:
            row = c.execute(
                "SELECT payload FROM continuity_flags WHERE id=?", (flag_id,)
            ).fetchone()
        return ContinuityFlag.model_validate_json(row["payload"]) if row else None

    def list_flags(self, book_id: str, generation: str) -> list[ContinuityFlag]:
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT payload FROM continuity_flags WHERE book_id=? AND generation=? ORDER BY id",
                (book_id, generation),
            ).fetchall()
        return [ContinuityFlag.model_validate_json(r["payload"]) for r in rows]

    def delete_flag_generation(self, book_id: str, generation: str) -> None:
        with self.db.transaction() as c:
            c.execute(
                "DELETE FROM continuity_flags WHERE book_id=? AND generation=?",
                (book_id, generation),
            )

    # -- reader fit ---------------------------------------------------------
    def save_fits(self, fits: Iterable) -> None:
        with self.db.transaction() as c:
            c.executemany(
                self._upsert("reader_fits", ['id', 'book_id', 'generation', 'chapter_seq', 'payload']),
                [(f.id, f.book_id, f.generation, f.chapter_seq, f.model_dump_json()) for f in fits],
            )

    def list_fits(self, book_id: str, generation: str) -> list:
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT payload FROM reader_fits WHERE book_id=? AND generation=? "
                "ORDER BY chapter_seq",
                (book_id, generation),
            ).fetchall()
        from .models import ChapterFit

        return [ChapterFit.model_validate_json(r["payload"]) for r in rows]

    def delete_fit_generation(self, book_id: str, generation: str) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM reader_fits WHERE book_id=? AND generation=?", (book_id, generation))

    # -- fact claims --------------------------------------------------------
    def save_facts(self, facts: Iterable[FactClaim]) -> None:
        with self.db.transaction() as c:
            c.executemany(
                self._upsert("fact_claims", ['id', 'book_id', 'generation', 'status', 'payload']),
                [(f.id, f.book_id, f.generation, f.status, f.model_dump_json()) for f in facts],
            )

    def get_fact(self, fact_id: str) -> FactClaim | None:
        with self.db.transaction() as c:
            row = c.execute("SELECT payload FROM fact_claims WHERE id=?", (fact_id,)).fetchone()
        return FactClaim.model_validate_json(row["payload"]) if row else None

    def list_facts(self, book_id: str, generation: str) -> list[FactClaim]:
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT payload FROM fact_claims WHERE book_id=? AND generation=? ORDER BY id",
                (book_id, generation),
            ).fetchall()
        return [FactClaim.model_validate_json(r["payload"]) for r in rows]

    def delete_fact_generation(self, book_id: str, generation: str) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM fact_claims WHERE book_id=? AND generation=?", (book_id, generation))

    # -- ai-writing signals -------------------------------------------------
    def save_ai_signals(self, signals: Iterable[AiSignal]) -> None:
        with self.db.transaction() as c:
            c.executemany(
                self._upsert("ai_signals", ['id', 'book_id', 'generation', 'chapter_seq', 'payload']),
                [(x.id, x.book_id, x.generation, x.chapter_seq, x.model_dump_json()) for x in signals],
            )

    def list_ai_signals(self, book_id: str, generation: str) -> list[AiSignal]:
        with self.db.transaction() as c:
            rows = c.execute(
                "SELECT payload FROM ai_signals WHERE book_id=? AND generation=? "
                "ORDER BY chapter_seq, id",
                (book_id, generation),
            ).fetchall()
        return [AiSignal.model_validate_json(r["payload"]) for r in rows]

    def save_ai_scan(self, scan: AiScan) -> None:
        with self.db.transaction() as c:
            c.execute(
                self._upsert("ai_scans", ['id', 'book_id', 'generation', 'payload']),
                (scan.id, scan.book_id, scan.generation, scan.model_dump_json()),
            )

    def get_ai_scan(self, book_id: str, generation: str) -> AiScan | None:
        with self.db.transaction() as c:
            row = c.execute(
                "SELECT payload FROM ai_scans WHERE book_id=? AND generation=?",
                (book_id, generation),
            ).fetchone()
        return AiScan.model_validate_json(row["payload"]) if row else None

    def delete_ai_generation(self, book_id: str, generation: str) -> None:
        with self.db.transaction() as c:
            c.execute("DELETE FROM ai_signals WHERE book_id=? AND generation=?", (book_id, generation))
            c.execute("DELETE FROM ai_scans WHERE book_id=? AND generation=?", (book_id, generation))

    # -- decisions --------------------------------------------------------
    def save_decision(self, decision: Decision) -> Decision:
        with self.db.transaction() as c:
            c.execute(
                "INSERT INTO decisions(id, edit_id, run_id, payload, created_at) VALUES (?,?,?,?,?)",
                (
                    decision.id,
                    decision.edit_id,
                    decision.run_id,
                    decision.model_dump_json(),
                    decision.created_at,
                ),
            )
        return decision

    def list_decisions(self, run_id: str | None = None) -> list[Decision]:
        q = "SELECT payload FROM decisions"
        args: list[object] = []
        if run_id:
            q += " WHERE run_id=?"
            args.append(run_id)
        q += " ORDER BY created_at"
        with self.db.transaction() as c:
            rows = c.execute(q, args).fetchall()
        return [Decision.model_validate_json(r["payload"]) for r in rows]

    # -- audit ------------------------------------------------------------
    def stats(self, book_id: str) -> dict[str, int]:
        with self.db.transaction() as c:
            paras = c.execute(
                "SELECT COUNT(*) FROM paragraphs WHERE book_id=? AND active=1", (book_id,)
            ).fetchone()[0]
            edits = c.execute(
                "SELECT COUNT(*) FROM edits WHERE book_id=?", (book_id,)
            ).fetchone()[0]
        return {"paragraphs": paras, "edits": edits}
