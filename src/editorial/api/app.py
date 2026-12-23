"""HTTP API + review UI.

Local mode is a single-operator tool: bind to localhost. Set
EDITORIAL_AUTH=required to enable bearer-token auth.
"""

from __future__ import annotations

import logging
import os
import re
import time
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlparse

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, Field

from .. import auth, config
from ..agents.archivist import Archivist, StubArchivist
from ..agents.continuity import ContinuityChecker, StubContinuityChecker
from ..agents.dev_edit import CardWriter, DevelopmentalEditor, StubCardWriter, StubDevelopmentalEditor
from ..agents.facts import FactExtractor, StubFactExtractor
from ..agents.line_edit import LineEditor, StubLineEditor
from ..agents.reader_fit import ReaderFit, StubReaderFit
from ..agents.llm import LLMConfigError
from ..ai_tells import ai_payload, analyze_ai_tells
from ..bible import bible_payload, build_bible, resolve_claim
from ..copyedit import copyedit_book
from ..continuity import (
    check_continuity,
    check_edit_continuity,
    continuity_payload,
    set_flag_status,
)
from ..develop import decide_query, develop_book, dev_payload
from ..export.reports import write_report
from ..facts import extract_facts, facts_payload, update_fact
from ..reader_fit import measure_reader_fit, reader_payload
from ..ingest.service import ingest_docx, slugify
from ..jobs import JobWorker, enqueue, recover_jobs
from ..models import Run, utcnow
from ..pipeline import decide, export_book, review_payload, run_line_edit
from ..storage import Store

STATIC = Path(__file__).parent / "static"
BOOK_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
ACTIVE_STATUSES = ("queued", "running")


@asynccontextmanager
async def lifespan(app: FastAPI):
    store = get_store()
    recovered = recover_jobs(store)
    failed = fail_stale_runs(store.active_run_ids())
    if recovered:
        log.warning("requeued %s interrupted job(s)", recovered)
    if failed:
        log.warning("marked %s orphaned run(s) as failed", failed)
    worker = JobWorker(store.path)
    worker.start()
    app.state.worker = worker
    try:
        yield
    finally:
        worker.stop()


app = FastAPI(title="Editorial Fleet", version="0.12.0", lifespan=lifespan)
LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}
log = logging.getLogger("editorial.http")

# Recent requests that hit a path this app does not serve. Almost always another
# local tool pointed at the UI port expecting an OpenAI-compatible server.
UNMATCHED: deque[dict] = deque(maxlen=50)


PUBLIC_PATHS = {"/", "/health", "/api/health", "/favicon.ico"}


@app.middleware("http")
async def auth_guard(request: Request, call_next):
    if not auth.enabled():
        request.state.user = {"id": "local", "email": "local", "role": "admin"}
        return await call_next(request)
    if request.url.path in PUBLIC_PATHS or request.method == "OPTIONS":
        return await call_next(request)

    header = request.headers.get("authorization", "")
    token = header[7:] if header.lower().startswith("bearer ") else ""
    user = auth.authenticate(token)
    if user is None:
        return JSONResponse(
            status_code=401,
            content={"detail": "authentication required"},
            headers={"WWW-Authenticate": "Bearer"},
        )
    if user.role == "viewer" and request.method not in ("GET", "HEAD"):
        return JSONResponse(status_code=403, content={"detail": "viewer is read-only"})
    if request.url.path.startswith("/api/users") and user.role != "admin":
        return JSONResponse(status_code=403, content={"detail": "admin role required"})
    if (
        request.url.path == "/api/settings"
        and request.method not in ("GET", "HEAD")
        and user.role != "admin"
    ):
        return JSONResponse(status_code=403, content={"detail": "admin role required"})
    request.state.user = user.model_dump()
    return await call_next(request)


class UserIn(BaseModel):
    email: str
    role: str = "editor"


@app.get("/api/users")
def get_users() -> dict:
    users = [
        {k: v for k, v in user.model_dump().items() if k != "token_hash"}
        for user in auth.list_users()
    ]
    return {"users": users}


@app.post("/api/users")
def create_user(body: UserIn) -> dict:
    try:
        user, token = auth.create_user(body.email, body.role)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {
        "user": {k: v for k, v in user.model_dump().items() if k != "token_hash"},
        "token": token,
    }


@app.delete("/api/users/{email}")
def delete_user(email: str) -> dict:
    if not auth.delete_user(email):
        raise HTTPException(404, "unknown user")
    return {"removed": email}


@app.get("/api/auth/me")
def whoami(request: Request) -> dict:
    return {"user": request.state.user, "auth_required": auth.enabled()}


@app.middleware("http")
async def record_unmatched(request: Request, call_next):
    response = await call_next(request)
    if response.status_code in (404, 405):
        entry = {
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "method": request.method,
            "path": request.url.path,
            "status": response.status_code,
            "user_agent": request.headers.get("user-agent", ""),
            "origin": request.headers.get("origin", ""),
            "client": request.client.host if request.client else "",
        }
        UNMATCHED.append(entry)
        log.warning(
            "unmatched %s %s -> %s from %s ua=%r origin=%r",
            entry["method"],
            entry["path"],
            entry["status"],
            entry["client"],
            entry["user_agent"],
            entry["origin"],
        )
    return response


@app.middleware("http")
async def reject_cross_origin(request: Request, call_next):
    """Keep a malicious web page from driving a localhost-only tool.

    JSON requests already require a CORS preflight; multipart uploads do not,
    so check Origin explicitly.
    """
    origin = request.headers.get("origin")
    if origin:
        host = (urlparse(origin).hostname or "").lower()
        request_host = (request.headers.get("host") or "").rsplit(":", 1)[0].strip("[]").lower()
        if host not in LOOPBACK_HOSTS and host != request_host:
            return JSONResponse(status_code=403, content={"detail": "cross-origin request refused"})
    return await call_next(request)


def get_store() -> Store:
    return Store(config.database_dsn())


def fail_stale_runs(active_run_ids: set[str] | None = None) -> int:
    """Mark runs with no queued/running job as failed after a restart."""
    store = get_store()
    active = set(active_run_ids or ())
    failed = 0
    for book in store.list_books():
        for run in store.list_runs(book.id):
            if run.status in ACTIVE_STATUSES and run.id not in active:
                run.status = "failed"
                run.error = (
                    "server restarted before this run finished. Batches that completed "
                    "were kept and are reviewable."
                )
                run.finished_at = utcnow()
                store.save_run(run)
                failed += 1
    return failed


def uploads_dir() -> Path:
    return Path(os.environ.get("EDITORIAL_UPLOADS", "uploads"))


def exports_dir() -> Path:
    return Path(os.environ.get("EDITORIAL_EXPORTS", "exports"))


class DecisionIn(BaseModel):
    action: str
    reason: str = ""


class RunIn(BaseModel):
    chapter: int | None = None
    live: bool = False
    model: str | None = None


class AcceptAllIn(BaseModel):
    category: str | None = None
    min_confidence: float = 0.0


class ExportIn(BaseModel):
    author: str = "Editorial Fleet"


class SettingsIn(BaseModel):
    base_url: str | None = None
    model: str | None = None
    api_key: str | None = None
    temperature: float | None = Field(default=None, ge=0.0, le=1.5)
    max_tokens: int | None = Field(default=None, ge=256, le=64000)
    clear_api_key: bool = False


class BibleIn(BaseModel):
    live: bool = False
    chapter: int | None = None


class ClaimResolveIn(BaseModel):
    action: str


class DevIn(BaseModel):
    live: bool = False
    chapter: int | None = None


class QueryDecisionIn(BaseModel):
    action: str
    reason: str = ""


class ContinuityIn(BaseModel):
    live: bool = False
    chapter: int | None = None


class FlagStatusIn(BaseModel):
    action: str


class EditCheckIn(BaseModel):
    live: bool = False


class ReaderIn(BaseModel):
    live: bool = False
    chapter: int | None = None


class FactsIn(BaseModel):
    live: bool = False
    chapter: int | None = None


class AiIn(BaseModel):
    chapter: int | None = None


class ReportIn(BaseModel):
    format: str = "docx"


class CopyIn(BaseModel):
    chapter: int | None = None


class FactUpdateIn(BaseModel):
    action: str
    source: str = ""
    source_url: str = ""
    note: str = ""


class BookPatch(BaseModel):
    title: str | None = None
    author: str | None = None
    style_sheet: str | None = None
    voice_samples: list[str] | None = None
    audience: str | None = None


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "review.html")


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "live_available": bool(os.environ.get("EDITORIAL_MODEL"))}


@app.get("/health")
def health_alias() -> dict:
    return {"ok": True}


@app.get("/api/diagnostics/unmatched")
def unmatched_requests() -> dict:
    return {"requests": list(UNMATCHED)}


@app.api_route(
    "/v1/{rest:path}",
    methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    include_in_schema=False,
)
def not_a_model_provider(rest: str) -> JSONResponse:
    return JSONResponse(
        status_code=404,
        content={
            "error": {
                "message": (
                    "This is the Editorial app, not an OpenAI-compatible model server. "
                    "Point the client at your provider instead (for DeepSeek: "
                    "https://api.deepseek.com/v1)."
                ),
                "type": "invalid_request_error",
                "code": "not_a_model_provider",
            }
        },
    )


def _is_own_address(base_url: str, request: Request) -> bool:
    """True when a configured provider URL points back at this app."""
    parsed = urlparse(base_url or "")
    if not parsed.hostname or parsed.hostname not in LOOPBACK_HOSTS:
        return False
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    request_port = request.url.port or (443 if request.url.scheme == "https" else 80)
    return port == request_port


def _reject_self_reference(base_url: str, request: Request) -> None:
    if _is_own_address(base_url, request):
        raise HTTPException(
            400,
            "That URL is the editorial app itself, not a model provider. "
            "Use your provider's API base URL (for DeepSeek: https://api.deepseek.com).",
        )


@app.get("/api/books")
def list_books() -> dict:
    store = get_store()
    books = []
    for b in store.list_books():
        runs = store.list_runs(b.id)
        books.append(
            {
                "id": b.id,
                "title": b.title,
                "author": b.author,
                "word_count": b.word_count,
                "revision": b.revision,
                "runs": len(runs),
                "latest_run": runs[0].id if runs else None,
            }
        )
    return {
        "books": books,
        "db": {"path": store.display_path, "name": store.display_name},
    }


@app.post("/api/books")
async def upload_book(
    file: UploadFile = File(...),
    book_id: str = Form(""),
    author: str = Form(""),
) -> dict:
    if not (file.filename or "").lower().endswith(".docx"):
        raise HTTPException(400, "only .docx files are accepted")
    bid = slugify(book_id.strip()) if book_id.strip() else slugify(Path(file.filename or "book").stem)
    if not BOOK_ID_RE.match(bid):
        raise HTTPException(400, "invalid book id")

    base = uploads_dir().resolve()
    base.mkdir(parents=True, exist_ok=True)
    dest = (base / f"{bid}.docx").resolve()
    if dest.parent != base:
        raise HTTPException(400, "invalid book id")
    dest.write_bytes(await file.read())

    try:
        book, paragraphs = ingest_docx(get_store(), dest, book_id=bid, author=author)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(422, f"could not ingest: {exc}") from exc

    return {"book": book.model_dump(), "paragraphs": len(paragraphs)}


@app.get("/api/books/{book_id}")
def get_book(book_id: str) -> dict:
    store = get_store()
    book = store.get_book(book_id)
    if book is None:
        raise HTTPException(404, "unknown book")
    runs = store.list_runs(book_id)
    chapters = []
    seen = set()
    for p in store.list_paragraphs(book_id):
        if p.kind == "heading" and p.chapter_seq not in seen:
            seen.add(p.chapter_seq)
            chapters.append({"seq": p.chapter_seq, "title": p.chapter_title})
    if any(p.chapter_seq == 0 and p.kind == "body" for p in store.list_paragraphs(book_id)):
        chapters.insert(0, {"seq": 0, "title": "(front matter)"})
    return {
        "book": book.model_dump(),
        "chapters": chapters,
        "runs": [r.model_dump() for r in runs],
        "stats": store.stats(book_id),
    }


@app.post("/api/books/{book_id}/runs")
def start_run(book_id: str, body: RunIn, request: Request) -> dict:
    store = get_store()
    book = store.get_book(book_id)
    if book is None:
        raise HTTPException(404, "unknown book")
    if any("tracked changes" in w.lower() for w in book.warnings):
        raise HTTPException(
            400,
            "source document already contains tracked changes; re-ingest a clean base revision",
        )

    active = next((r for r in store.list_runs(book_id) if r.status in ACTIVE_STATUSES), None)
    if active is not None:
        raise HTTPException(
            409,
            f"run {active.id} is already {active.status} for this book; wait for it to finish",
        )

    if body.live:
        _reject_self_reference(config.resolve().base_url, request)
        try:
            resolved = config.resolve()
            editor: object = LineEditor(
                config.build_client(),
                model=body.model or resolved.model,
                max_tokens=resolved.max_tokens,
            )
        except LLMConfigError as exc:
            raise HTTPException(400, str(exc)) from exc
    else:
        editor = StubLineEditor()

    run = Run(
        book_id=book_id,
        stage="line_edit",
        status="queued",
        model=getattr(editor, "model", None) or "stub",
        mode=getattr(editor, "mode", "stub"),
    )
    store.save_run(run)
    pending = run.model_copy()

    enqueue(
        store,
        run,
        run.stage,
        {
            "live": getattr(body, "live", False),
            "model": getattr(body, "model", None),
            "chapter": getattr(body, "chapter", None),
        },
    )
    return {"run": pending.model_dump()}


@app.post("/api/books/{book_id}/bible")
def start_bible(book_id: str, body: BibleIn, request: Request) -> dict:
    store = get_store()
    book = store.get_book(book_id)
    if book is None:
        raise HTTPException(404, "unknown book")
    if any("tracked changes" in w.lower() for w in book.warnings):
        raise HTTPException(
            400,
            "source document already contains tracked changes; re-ingest a clean base revision",
        )
    active = next((r for r in store.list_runs(book_id) if r.status in ACTIVE_STATUSES), None)
    if active is not None:
        raise HTTPException(409, f"run {active.id} is already {active.status} for this book")

    if body.live:
        _reject_self_reference(config.resolve().base_url, request)
        try:
            resolved = config.resolve()
            archivist: object = Archivist(
                config.build_client(),
                model=resolved.model,
                max_tokens=resolved.max_tokens,
            )
        except LLMConfigError as exc:
            raise HTTPException(400, str(exc)) from exc
    else:
        archivist = StubArchivist()

    run = Run(
        book_id=book_id,
        stage="bible",
        status="queued",
        model=getattr(archivist, "model", None) or "stub",
        mode=getattr(archivist, "mode", "stub"),
    )
    store.save_run(run)
    queued = run.model_copy()

    enqueue(
        store,
        run,
        run.stage,
        {
            "live": getattr(body, "live", False),
            "model": getattr(body, "model", None),
            "chapter": getattr(body, "chapter", None),
        },
    )
    return {"run": queued.model_dump()}


@app.get("/api/books/{book_id}/bible")
def get_bible(book_id: str) -> dict:
    try:
        return bible_payload(get_store(), book_id)
    except KeyError as exc:
        raise HTTPException(404, "unknown book") from exc


@app.post("/api/claims/{claim_id}/resolve")
def resolve(claim_id: str, body: ClaimResolveIn) -> dict:
    try:
        claim = resolve_claim(get_store(), claim_id, body.action)
    except KeyError as exc:
        raise HTTPException(404, "unknown claim") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"claim": claim.model_dump()}


@app.post("/api/books/{book_id}/develop")
def start_develop(book_id: str, body: DevIn, request: Request) -> dict:
    store = get_store()
    book = store.get_book(book_id)
    if book is None:
        raise HTTPException(404, "unknown book")
    if any("tracked changes" in w.lower() for w in book.warnings):
        raise HTTPException(
            400,
            "source document already contains tracked changes; re-ingest a clean base revision",
        )
    active = next((r for r in store.list_runs(book_id) if r.status in ACTIVE_STATUSES), None)
    if active is not None:
        raise HTTPException(409, f"run {active.id} is already {active.status} for this book")

    if body.live:
        _reject_self_reference(config.resolve().base_url, request)
        try:
            resolved = config.resolve()
            client = config.build_client()
            writer: object = CardWriter(
                client, model=resolved.model, max_tokens=resolved.max_tokens
            )
            editor: object = DevelopmentalEditor(
                client, model=resolved.model, max_tokens=resolved.max_tokens
            )
        except LLMConfigError as exc:
            raise HTTPException(400, str(exc)) from exc
    else:
        writer = StubCardWriter()
        editor = StubDevelopmentalEditor()

    run = Run(
        book_id=book_id,
        stage="develop",
        status="queued",
        model=getattr(writer, "model", None) or "stub",
        mode=getattr(writer, "mode", "stub"),
    )
    store.save_run(run)
    queued = run.model_copy()

    enqueue(
        store,
        run,
        run.stage,
        {
            "live": getattr(body, "live", False),
            "model": getattr(body, "model", None),
            "chapter": getattr(body, "chapter", None),
        },
    )
    return {"run": queued.model_dump()}


@app.get("/api/books/{book_id}/dev")
def get_dev(book_id: str) -> dict:
    try:
        return dev_payload(get_store(), book_id)
    except KeyError as exc:
        raise HTTPException(404, "unknown book") from exc


@app.post("/api/dev/queries/{query_id}/decision")
def set_query_decision(query_id: str, body: QueryDecisionIn) -> dict:
    try:
        query = decide_query(get_store(), query_id, body.action, body.reason)
    except KeyError as exc:
        raise HTTPException(404, "unknown query") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"query": query.model_dump()}


@app.post("/api/books/{book_id}/reader")
def start_reader(book_id: str, body: ReaderIn, request: Request) -> dict:
    store = get_store()
    book = store.get_book(book_id)
    if book is None:
        raise HTTPException(404, "unknown book")
    active = next((r for r in store.list_runs(book_id) if r.status in ACTIVE_STATUSES), None)
    if active is not None:
        raise HTTPException(409, f"run {active.id} is already {active.status} for this book")

    if body.live:
        _reject_self_reference(config.resolve().base_url, request)
        try:
            resolved = config.resolve()
            measurer: object = ReaderFit(
                config.build_client(), model=resolved.model, max_tokens=resolved.max_tokens
            )
        except LLMConfigError as exc:
            raise HTTPException(400, str(exc)) from exc
    else:
        measurer = StubReaderFit()

    run = Run(
        book_id=book_id,
        stage="reader",
        status="queued",
        model=getattr(measurer, "model", None) or "stub",
        mode=getattr(measurer, "mode", "stub"),
    )
    store.save_run(run)
    queued = run.model_copy()

    enqueue(
        store,
        run,
        run.stage,
        {
            "live": getattr(body, "live", False),
            "model": getattr(body, "model", None),
            "chapter": getattr(body, "chapter", None),
        },
    )
    return {"run": queued.model_dump()}


@app.get("/api/books/{book_id}/reader")
def get_reader(book_id: str) -> dict:
    try:
        return reader_payload(get_store(), book_id)
    except KeyError as exc:
        raise HTTPException(404, "unknown book") from exc


@app.post("/api/books/{book_id}/facts")
def start_facts(book_id: str, body: FactsIn, request: Request) -> dict:
    store = get_store()
    book = store.get_book(book_id)
    if book is None:
        raise HTTPException(404, "unknown book")
    active = next((r for r in store.list_runs(book_id) if r.status in ACTIVE_STATUSES), None)
    if active is not None:
        raise HTTPException(409, f"run {active.id} is already {active.status} for this book")

    if body.live:
        _reject_self_reference(config.resolve().base_url, request)
        try:
            resolved = config.resolve()
            extractor: object = FactExtractor(
                config.build_client(), model=resolved.model, max_tokens=resolved.max_tokens
            )
        except LLMConfigError as exc:
            raise HTTPException(400, str(exc)) from exc
    else:
        extractor = StubFactExtractor()

    run = Run(
        book_id=book_id,
        stage="facts",
        status="queued",
        model=getattr(extractor, "model", None) or "stub",
        mode=getattr(extractor, "mode", "stub"),
    )
    store.save_run(run)
    queued = run.model_copy()

    enqueue(
        store,
        run,
        run.stage,
        {
            "live": getattr(body, "live", False),
            "model": getattr(body, "model", None),
            "chapter": getattr(body, "chapter", None),
        },
    )
    return {"run": queued.model_dump()}


@app.get("/api/books/{book_id}/facts")
def get_facts(book_id: str) -> dict:
    try:
        return facts_payload(get_store(), book_id)
    except KeyError as exc:
        raise HTTPException(404, "unknown book") from exc


@app.post("/api/facts/{fact_id}")
def set_fact(fact_id: str, body: FactUpdateIn) -> dict:
    try:
        fact = update_fact(
            get_store(),
            fact_id,
            body.action,
            source=body.source,
            source_url=body.source_url,
            note=body.note,
        )
    except KeyError as exc:
        raise HTTPException(404, "unknown claim") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"claim": fact.model_dump()}


@app.post("/api/books/{book_id}/copy")
def start_copy(book_id: str, body: CopyIn) -> dict:
    store = get_store()
    if store.get_book(book_id) is None:
        raise HTTPException(404, "unknown book")
    active = next((r for r in store.list_runs(book_id) if r.status in ACTIVE_STATUSES), None)
    if active is not None:
        raise HTTPException(409, f"run {active.id} is already {active.status} for this book")

    run = Run(book_id=book_id, stage="copy", status="queued", model="rules", mode="local")
    store.save_run(run)
    queued = run.model_copy()

    enqueue(
        store,
        run,
        run.stage,
        {
            "live": getattr(body, "live", False),
            "model": getattr(body, "model", None),
            "chapter": getattr(body, "chapter", None),
        },
    )
    return {"run": queued.model_dump()}


@app.post("/api/books/{book_id}/report")
def export_report(book_id: str, body: ReportIn) -> dict:
    if not BOOK_ID_RE.match(book_id):
        raise HTTPException(400, "invalid book id")
    store = get_store()
    if store.get_book(book_id) is None:
        raise HTTPException(404, "unknown book")
    try:
        path = write_report(store, book_id, exports_dir(), body.format)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"report failed: {exc}") from exc
    return {
        "name": path.name,
        "format": body.format,
        "url": f"/api/exports/{path.name}",
    }


@app.post("/api/books/{book_id}/ai")
def start_ai(book_id: str, body: AiIn) -> dict:
    store = get_store()
    if store.get_book(book_id) is None:
        raise HTTPException(404, "unknown book")
    active = next((r for r in store.list_runs(book_id) if r.status in ACTIVE_STATUSES), None)
    if active is not None:
        raise HTTPException(409, f"run {active.id} is already {active.status} for this book")

    run = Run(book_id=book_id, stage="ai", status="queued", model="heuristic", mode="local")
    store.save_run(run)
    queued = run.model_copy()

    enqueue(
        store,
        run,
        run.stage,
        {
            "live": getattr(body, "live", False),
            "model": getattr(body, "model", None),
            "chapter": getattr(body, "chapter", None),
        },
    )
    return {"run": queued.model_dump()}


@app.get("/api/books/{book_id}/ai")
def get_ai(book_id: str) -> dict:
    try:
        return ai_payload(get_store(), book_id)
    except KeyError as exc:
        raise HTTPException(404, "unknown book") from exc


@app.get("/api/books/{book_id}/scenes")
def list_scenes(book_id: str) -> dict:
    store = get_store()
    book = store.get_book(book_id)
    if book is None:
        raise HTTPException(404, "unknown book")
    scenes = store.list_scenes(book_id, book.revision)
    return {"revision": book.revision, "scenes": [s.model_dump() for s in scenes]}


@app.get("/api/books/{book_id}/revisions")
def list_revisions(book_id: str) -> dict:
    store = get_store()
    book = store.get_book(book_id)
    if book is None:
        raise HTTPException(404, "unknown book")
    revisions = store.list_revisions(book_id)
    return {
        "current": book.revision,
        "revisions": [r.model_dump() for r in revisions],
    }


@app.get("/api/books/{book_id}/revisions/{number}")
def get_revision(book_id: str, number: int) -> dict:
    revision = get_store().get_revision(book_id, number)
    if revision is None:
        raise HTTPException(404, "unknown revision")
    return {"revision": revision.model_dump()}


@app.post("/api/books/{book_id}/continuity")
def start_continuity(book_id: str, body: ContinuityIn, request: Request) -> dict:
    store = get_store()
    book = store.get_book(book_id)
    if book is None:
        raise HTTPException(404, "unknown book")
    if not book.bible_generation:
        raise HTTPException(400, "build the story bible first — continuity needs canonical facts")
    canonical = store.list_claims(book_id, book.bible_generation, status="canonical")
    if not canonical:
        raise HTTPException(400, "the story bible has no canonical claims; resolve disputes first")
    active = next((r for r in store.list_runs(book_id) if r.status in ACTIVE_STATUSES), None)
    if active is not None:
        raise HTTPException(409, f"run {active.id} is already {active.status} for this book")

    if body.live:
        _reject_self_reference(config.resolve().base_url, request)
        try:
            resolved = config.resolve()
            checker: object = ContinuityChecker(
                config.build_client(),
                model=resolved.model,
                max_tokens=resolved.max_tokens,
            )
        except LLMConfigError as exc:
            raise HTTPException(400, str(exc)) from exc
    else:
        checker = StubContinuityChecker()

    run = Run(
        book_id=book_id,
        stage="continuity",
        status="queued",
        model=getattr(checker, "model", None) or "stub",
        mode=getattr(checker, "mode", "stub"),
    )
    store.save_run(run)
    queued = run.model_copy()

    enqueue(
        store,
        run,
        run.stage,
        {
            "live": getattr(body, "live", False),
            "model": getattr(body, "model", None),
            "chapter": getattr(body, "chapter", None),
        },
    )
    return {"run": queued.model_dump()}


@app.get("/api/books/{book_id}/continuity")
def get_continuity(book_id: str) -> dict:
    try:
        return continuity_payload(get_store(), book_id)
    except KeyError as exc:
        raise HTTPException(404, "unknown book") from exc


@app.post("/api/continuity/flags/{flag_id}/status")
def update_flag(flag_id: str, body: FlagStatusIn) -> dict:
    try:
        flag = set_flag_status(get_store(), flag_id, body.action)
    except KeyError as exc:
        raise HTTPException(404, "unknown flag") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"flag": flag.model_dump()}


@app.post("/api/edits/{edit_id}/continuity")
def check_edit(edit_id: str, body: EditCheckIn) -> dict:
    store = get_store()
    if body.live:
        try:
            resolved = config.resolve()
            checker: object = ContinuityChecker(
                config.build_client(),
                model=resolved.model,
                max_tokens=resolved.max_tokens,
            )
        except LLMConfigError as exc:
            raise HTTPException(400, str(exc)) from exc
    else:
        checker = StubContinuityChecker()
    try:
        flags = check_edit_continuity(store, edit_id, checker)
    except KeyError as exc:
        raise HTTPException(404, "unknown edit") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"flags": flags}


@app.get("/api/runs/{run_id}/status")
def get_run_status(run_id: str) -> dict:
    run = get_store().get_run(run_id)
    if run is None:
        raise HTTPException(404, "unknown run")
    return {"run": run.model_dump()}


@app.get("/api/runs/{run_id}")
def get_run(run_id: str) -> dict:
    try:
        return review_payload(get_store(), run_id)
    except KeyError as exc:
        raise HTTPException(404, "unknown run") from exc


@app.post("/api/edits/{edit_id}/decision")
def set_decision(edit_id: str, body: DecisionIn) -> dict:
    try:
        edit = decide(get_store(), edit_id, body.action, reason=body.reason)
    except KeyError as exc:
        raise HTTPException(404, "unknown edit") from exc
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"edit": edit.model_dump()}


@app.post("/api/runs/{run_id}/accept-all")
def accept_all(run_id: str, body: AcceptAllIn) -> dict:
    store = get_store()
    edits = store.list_edits(run_id=run_id, status="proposed")
    accepted = 0
    for e in edits:
        if body.category and e.category != body.category:
            continue
        if e.confidence < body.min_confidence:
            continue
        decide(store, e.id, "accept", reason="bulk accept", actor="operator")
        accepted += 1
    return {"accepted": accepted}


@app.post("/api/books/{book_id}/export")
def export(book_id: str, body: ExportIn) -> dict:
    if not BOOK_ID_RE.match(book_id):
        raise HTTPException(400, "invalid book id")
    store = get_store()
    book = store.get_book(book_id)
    if book is None:
        raise HTTPException(404, "unknown book")

    base = exports_dir().resolve()
    base.mkdir(parents=True, exist_ok=True)
    from datetime import datetime

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    out = (base / f"{slugify(book_id)}-{stamp}-tracked.docx").resolve()
    if out.parent != base:
        raise HTTPException(400, "invalid export path")
    try:
        report, clean = export_book(store, book_id, out, author=body.author)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"export failed: {exc}") from exc

    return {
        "report": report.__dict__,
        "tracked": f"/api/exports/{out.name}",
        "clean": f"/api/exports/{clean.name}" if clean else None,
    }


@app.get("/api/settings")
def get_settings() -> dict:
    return config.public_settings()


@app.put("/api/settings")
def put_settings(body: SettingsIn, request: Request) -> dict:
    if body.base_url:
        _reject_self_reference(body.base_url, request)
    try:
        config.update_settings(
            base_url=body.base_url,
            model=body.model,
            api_key=body.api_key,
            temperature=body.temperature,
            max_tokens=body.max_tokens,
            clear_api_key=body.clear_api_key,
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(500, f"could not save settings: {exc}") from exc
    return config.public_settings()


@app.post("/api/settings/test")
def test_settings(request: Request, body: SettingsIn | None = None) -> dict:
    saved = config.ProviderSettings.load()
    body = body or SettingsIn()
    merged = config.ProviderSettings(
        base_url=(body.base_url if body.base_url is not None else saved.base_url).strip(),
        model=(body.model if body.model is not None else saved.model).strip(),
        api_key=(body.api_key or saved.api_key).strip(),
        temperature=body.temperature if body.temperature is not None else saved.temperature,
    )
    if body.base_url:
        _reject_self_reference(body.base_url, request)
    resolved = config.resolve(merged)
    if not resolved.ready:
        raise HTTPException(400, "Missing " + ", ".join(resolved.missing) + ". " + config.MISSING_HINT)

    try:
        client = config.build_client(merged, timeout=25.0)
        started = time.perf_counter()
        result = client.chat(
            system="You are a connectivity check.",
            user="Reply with the single word OK.",
            max_tokens=128,
            temperature=0.0,
        )
        elapsed = round((time.perf_counter() - started) * 1000)
    except Exception as exc:  # noqa: BLE001 - provider errors are reported, not raised
        raise HTTPException(502, f"provider test failed: {exc}") from exc

    return {
        "ok": True,
        "latency_ms": elapsed,
        "model": resolved.model,
        "reply": result.text.strip()[:80],
        "tokens_in": result.tokens_in,
        "tokens_out": result.tokens_out,
    }


@app.patch("/api/books/{book_id}")
def patch_book(book_id: str, body: BookPatch) -> dict:
    store = get_store()
    book = store.get_book(book_id)
    if book is None:
        raise HTTPException(404, "unknown book")

    if body.title is not None and body.title.strip():
        book.title = body.title.strip()
    if body.author is not None:
        book.author = body.author.strip()
    if body.style_sheet is not None:
        book.style_sheet = body.style_sheet.strip()[:20000]
    if body.voice_samples is not None:
        book.voice_samples = [s.strip() for s in body.voice_samples if s.strip()][:10]
    if body.audience is not None:
        book.audience = body.audience.strip()[:200]
    store.save_book(book)
    return {"book": book.model_dump()}


@app.get("/api/books/{book_id}/exports")
def list_exports(book_id: str) -> dict:
    if not BOOK_ID_RE.match(book_id):
        raise HTTPException(400, "invalid book id")
    directory = exports_dir()
    items = []
    if directory.exists():
        for path in sorted(directory.glob(f"{book_id}-*.docx"), key=lambda p: p.stat().st_mtime, reverse=True):
            stat = path.stat()
            items.append(
                {
                    "name": path.name,
                    "url": f"/api/exports/{path.name}",
                    "bytes": stat.st_size,
                    "modified": int(stat.st_mtime),
                    "kind": "clean" if path.stem.endswith("-clean") else "tracked",
                }
            )
    return {"exports": items}


EXPORT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,160}\.(docx|md|csv)$")


@app.get("/api/exports/{name}")
def download_export(name: str) -> FileResponse:
    if ".." in name or not EXPORT_NAME_RE.match(name):
        raise HTTPException(404, "not found")
    media = {
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".md": "text/markdown; charset=utf-8",
        ".csv": "text/csv; charset=utf-8",
    }
    base = exports_dir().resolve()
    # Resolve by listing the directory: the request value selects an existing
    # file by name, it never becomes a path component.
    path = None
    if base.is_dir():
        for candidate in base.iterdir():
            if candidate.name == name and candidate.is_file():
                path = candidate.resolve()
                break
    if path is None or path.parent != base or path.suffix.lower() not in media:
        raise HTTPException(404, "not found")
    return FileResponse(path, filename=path.name, media_type=media[path.suffix.lower()])


@app.exception_handler(Exception)
def unhandled(request, exc: Exception) -> JSONResponse:  # pragma: no cover - safety net
    return JSONResponse(status_code=500, content={"detail": f"{type(exc).__name__}: {exc}"})
