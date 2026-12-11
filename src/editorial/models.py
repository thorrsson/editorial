"""Typed domain objects.

The central rule of this system: nothing mutates manuscript text. Agents emit
`Edit`/`Query` proposals, a human decides, and application is a separate step.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field, field_validator

Category = Literal["line", "copy", "continuity", "structural"]
EntityKind = Literal["character", "place", "object", "organization", "concept", "event"]
ClaimStatus = Literal["canonical", "disputed", "superseded"]
DevQueryKind = Literal["structure", "pacing", "character", "stakes", "clarity"]
Severity = Literal["low", "medium", "high"]
QueryStatus = Literal["proposed", "accepted", "rejected"]
FlagStatus = Literal["open", "acknowledged", "dismissed"]
FactKind = Literal["number", "date", "name", "quote", "causal", "other"]
FactStatus = Literal["unsupported", "supported", "disputed"]
JobStatus = Literal["queued", "running", "done", "failed"]
EditStatus = Literal["proposed", "accepted", "rejected", "stale", "invalid"]
RunStatus = Literal["queued", "running", "done", "failed"]


def _id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class Book(BaseModel):
    id: str
    title: str
    author: str = ""
    source_path: str = ""
    word_count: int = 0
    revision: int = 1
    chapter_detection: str = "headings"
    warnings: list[str] = Field(default_factory=list)
    voice_samples: list[str] = Field(default_factory=list)
    style_sheet: str = ""
    # run id of the currently published story bible (old generations are kept)
    bible_generation: str = ""
    # run id of the currently published developmental read
    dev_generation: str = ""
    # run id of the currently published continuity report
    continuity_generation: str = ""
    # run id of the currently published reader-fit report
    reader_generation: str = ""
    # run id of the currently published fact-claims ledger
    fact_generation: str = ""
    # run id of the currently published AI-writing signal report
    ai_generation: str = ""
    # who this book is for, used by the reader-fit pass
    audience: str = ""
    created_at: str = Field(default_factory=utcnow)


class Paragraph(BaseModel):
    """One addressable unit of the manuscript.

    `id` is content-derived (see ingest.ids), so it is stable across re-uploads
    when the text is unchanged — which is what keeps accepted edits valid.
    """

    id: str
    book_id: str
    chapter_seq: int
    chapter_title: str
    seq: int  # index within chapter
    docx_index: int  # index within `Document.paragraphs`
    text: str
    style: str = ""
    kind: Literal["body", "heading"] = "body"
    editable: bool = True
    edit_block_reason: str = ""
    scene_seq: int = 0
    revision: int = 1
    active: bool = True

    @property
    def is_heading(self) -> bool:
        return self.kind == "heading"


class EditProposal(BaseModel):
    """What an agent is allowed to say about a paragraph.

    Agents quote a substring (`find`) rather than emitting character offsets;
    offsets are resolved and validated server-side.
    """

    paragraph_id: str
    find: str
    replace: str
    category: Category = "line"
    rationale: str = ""
    confidence: float = 0.5

    @field_validator("find")
    @classmethod
    def _find_not_empty(cls, v: str) -> str:
        if not v:
            raise ValueError("find must be a non-empty substring")
        return v

    @field_validator("confidence")
    @classmethod
    def _clamp(cls, v: float) -> float:
        return max(0.0, min(1.0, v))


class LineEditResult(BaseModel):
    """Structured output of the line-edit pass."""

    edits: list[EditProposal] = Field(default_factory=list)
    notes: str = ""


class Edit(BaseModel):
    """A resolved, addressable proposed change."""

    id: str = Field(default_factory=lambda: _id("e"))
    run_id: str
    book_id: str
    paragraph_id: str
    char_start: int
    char_end: int
    original: str
    replacement: str
    category: Category = "line"
    rationale: str = ""
    confidence: float = 0.5
    status: EditStatus = "proposed"
    status_reason: str = ""
    created_at: str = Field(default_factory=utcnow)

    @property
    def span(self) -> tuple[int, int]:
        return self.char_start, self.char_end


class Rejection(BaseModel):
    """A proposal that never became an Edit, kept for debuggability."""

    paragraph_id: str
    find: str
    reason: str


class Run(BaseModel):
    id: str = Field(default_factory=lambda: _id("r"))
    book_id: str
    stage: str = "line_edit"
    status: RunStatus = "running"
    model: str = ""
    mode: str = "stub"  # stub | live
    revision: int = 0  # manuscript revision this ran against
    edit_count: int = 0
    rejected_proposals: int = 0
    progress_done: int = 0
    progress_total: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    notes: str = ""
    error: str = ""
    created_at: str = Field(default_factory=utcnow)
    started_at: str = ""
    finished_at: str = ""


class Decision(BaseModel):
    id: str = Field(default_factory=lambda: _id("d"))
    edit_id: str  # target id (edit, claim, or dev query)
    run_id: str
    target_type: Literal["edit", "claim", "query", "flag", "fact"] = "edit"
    actor: str = "editor"
    action: str
    reason: str = ""
    created_at: str = Field(default_factory=utcnow)


class Entity(BaseModel):
    """A person, place, thing, organization, or concept in the story bible."""

    id: str = Field(default_factory=lambda: _id("ent"))
    book_id: str
    generation: str
    kind: EntityKind = "character"
    name: str
    aliases: list[str] = Field(default_factory=list)
    first_chapter: int = 0
    created_at: str = Field(default_factory=utcnow)


class Claim(BaseModel):
    """One explicit fact about an entity, quoted from the manuscript.

    Claims are append-only per generation. Contradictions are represented as
    multiple rows with `disputed` status, never by overwriting a value.
    """

    id: str = Field(default_factory=lambda: _id("c"))
    book_id: str
    generation: str
    entity_id: str
    subject: str  # canonical entity name at extraction time
    predicate: str
    value: str
    paragraph_id: str
    chapter_seq: int
    quote: str
    confidence: float = 0.7
    status: ClaimStatus = "canonical"
    note: str = ""
    created_at: str = Field(default_factory=utcnow)


class ChapterCard(BaseModel):
    """A structural summary of one chapter, used by the developmental editor."""

    id: str = Field(default_factory=lambda: _id("card"))
    book_id: str
    generation: str
    chapter_seq: int
    title: str
    summary: str
    pov: str = ""
    events: list[str] = Field(default_factory=list)
    ending_hook: str = ""
    tension: int = 3  # 1 (flat) .. 5 (unbearable)
    word_count: int = 0
    notes: str = ""
    created_at: str = Field(default_factory=utcnow)


class DevQuery(BaseModel):
    """A structural note. Gate A: proposed -> accepted/rejected by the editor."""

    id: str = Field(default_factory=lambda: _id("dq"))
    book_id: str
    generation: str
    chapter_seq: int = 0  # 0 = book-level
    kind: DevQueryKind = "structure"
    severity: Severity = "medium"
    issue: str
    suggestion: str = ""
    evidence: str = ""
    status: QueryStatus = "proposed"
    created_at: str = Field(default_factory=utcnow)


class EditorialLetter(BaseModel):
    id: str = Field(default_factory=lambda: _id("letter"))
    book_id: str
    generation: str
    content: str
    created_at: str = Field(default_factory=utcnow)


class RevisionSample(BaseModel):
    kind: Literal["modified", "added", "removed"] = "modified"
    chapter_seq: int = 0
    before: str = ""
    after: str = ""


class Revision(BaseModel):
    """One ingested version of the manuscript, plus a diff against its parent."""

    id: str = Field(default_factory=lambda: _id("rev"))
    book_id: str
    number: int
    created_at: str = Field(default_factory=utcnow)
    source_path: str = ""
    word_count: int = 0
    paragraph_count: int = 0
    words_before: int = 0
    unchanged: int = 0
    added: int = 0
    removed: int = 0
    changed: int = 0
    edits_reanchored: int = 0
    edits_stale: int = 0
    chapters_added: list[str] = Field(default_factory=list)
    chapters_removed: list[str] = Field(default_factory=list)
    samples: list[RevisionSample] = Field(default_factory=list)


class ContinuityFlag(BaseModel):
    """A passage that contradicts a canonical claim in the story bible."""

    id: str = Field(default_factory=lambda: _id("cf"))
    book_id: str
    generation: str
    chapter_seq: int
    paragraph_id: str = ""
    entity_id: str = ""
    subject: str
    predicate: str
    expected: str
    found: str
    quote: str
    severity: Severity = "medium"
    note: str = ""
    status: FlagStatus = "open"
    created_at: str = Field(default_factory=utcnow)


class FitPoint(BaseModel):
    kind: Literal["confusion", "stop"] = "confusion"
    quote: str
    why: str = ""
    paragraph_id: str = ""


class ChapterFit(BaseModel):
    """One chapter read as a target reader would read it."""

    id: str = Field(default_factory=lambda: _id("fit"))
    book_id: str
    generation: str
    chapter_seq: int
    title: str
    word_count: int = 0
    engagement: int = 3
    clarity: int = 3
    tension: int = 3
    emotional_impact: int = 3
    hook: int = 3
    summary: str = ""
    points: list[FitPoint] = Field(default_factory=list)
    created_at: str = Field(default_factory=utcnow)


class FactClaim(BaseModel):
    """A checkable assertion in a non-fiction manuscript, with its evidence."""

    id: str = Field(default_factory=lambda: _id("fact"))
    book_id: str
    generation: str
    chapter_seq: int
    paragraph_id: str = ""
    quote: str
    statement: str
    kind: FactKind = "other"
    status: FactStatus = "unsupported"
    source: str = ""
    source_url: str = ""
    note: str = ""
    confidence: float = 0.7
    created_at: str = Field(default_factory=utcnow)


class AiSignal(BaseModel):
    """A passage that carries patterns commonly seen in LLM-generated prose.

    This is evidence of a pattern, not proof of authorship. False positives are
    expected for formal or heavily edited prose.
    """

    id: str = Field(default_factory=lambda: _id("ai"))
    book_id: str
    generation: str
    chapter_seq: int
    paragraph_id: str = ""
    quote: str
    score: int = 0
    categories: list[str] = Field(default_factory=list)
    matches: list[str] = Field(default_factory=list)
    created_at: str = Field(default_factory=utcnow)


class AiScan(BaseModel):
    """Book-level summary of an AI-signal pass, including sub-threshold scores."""

    id: str = Field(default_factory=lambda: _id("scan"))
    book_id: str
    generation: str
    examined: int = 0
    flagged: int = 0
    average_score: float = 0.0
    median_score: float = 0.0
    percent_any: float = 0.0
    percent_flagged: float = 0.0
    book_level: str = "low"
    chapter_stats: dict = Field(default_factory=dict)
    created_at: str = Field(default_factory=utcnow)


class Scene(BaseModel):
    """A scene boundary inside a chapter, from explicit scene breaks."""

    id: str
    book_id: str
    revision: int
    chapter_seq: int
    seq: int
    title: str = ""
    start_paragraph_id: str = ""
    end_paragraph_id: str = ""
    word_count: int = 0


class Job(BaseModel):
    """A durable unit of work. Run rows carry the outputs; jobs carry intent."""

    id: str = Field(default_factory=lambda: _id("job"))
    book_id: str
    run_id: str
    kind: str
    params: dict = Field(default_factory=dict)
    status: JobStatus = "queued"
    attempts: int = 0
    created_at: str = Field(default_factory=utcnow)
    started_at: str = ""
    finished_at: str = ""
    error: str = ""


class Checkpoint(BaseModel):
    """A completed unit of a resumable run (usually one chapter)."""

    id: str
    run_id: str
    stage: str
    unit: str
    created_at: str = Field(default_factory=utcnow)


class User(BaseModel):
    id: str
    email: str
    role: Literal["viewer", "editor", "admin"]
    token_hash: str
    created_at: str
