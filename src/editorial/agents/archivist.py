"""The Archivist: turn prose into a claims ledger.

Extraction is deliberately conservative. A missing fact is cheap; an invented
one poisons the continuity checker and the developmental read.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from ..models import Book, Entity, Paragraph
from .llm import ChatResult, LLMClient, LLMError, ModelEmptyResponse, ModelTruncated, extract_json

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "bible_extract.v1.md"

ALLOWED_PREDICATES = {
    "eye_color",
    "hair_color",
    "age",
    "height",
    "build",
    "species",
    "gender",
    "pronouns",
    "birthplace",
    "nationality",
    "occupation",
    "rank",
    "real_name",
    "home",
    "language",
    "religion",
    "allegiance",
}

ENTITY_KINDS = {"character", "place", "object", "organization", "concept", "event"}

MAX_BATCH_CHARS = 6000
MAX_SPLIT_DEPTH = 2
MAX_ROSTER = 60


class ExtractedEntity(BaseModel):
    name: str
    kind: str = "character"
    aliases: list[str] = Field(default_factory=list)


class ExtractedClaim(BaseModel):
    paragraph_id: str = ""
    subject: str
    predicate: str
    value: str
    quote: str
    confidence: float = 0.7


class BibleExtraction(BaseModel):
    entities: list[ExtractedEntity] = Field(default_factory=list)
    claims: list[ExtractedClaim] = Field(default_factory=list)
    notes: str = ""


@dataclass
class BiblePassResult:
    extraction: BibleExtraction = field(default_factory=BibleExtraction)
    tokens_in: int = 0
    tokens_out: int = 0
    mode: str = "stub"
    model: str = ""


def _cdata(text: str) -> str:
    return "<![CDATA[" + text.replace("]]>", "]] >") + "]]>"


def normalize_predicate(raw: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", (raw or "").strip().lower()).strip("_")


def roster_for(text: str, entities: list[Entity], limit: int = MAX_ROSTER) -> list[Entity]:
    """Only send entities that plausibly appear in this batch.

    Keeps prompts small on a 200k-word book and makes alias resolution local.
    """
    haystack = text.lower()
    matched: list[Entity] = []
    for ent in entities:
        names = [ent.name, *ent.aliases]
        if any(len(n) >= 3 and n.lower() in haystack for n in names):
            matched.append(ent)
    if len(matched) > limit:
        matched = matched[:limit]
    if len(matched) < 25:
        for ent in entities[-25:]:
            if ent not in matched:
                matched.append(ent)
    return matched[:limit]


class Archivist:
    """LLM-backed extraction. One call per batch, split on truncation."""

    mode = "live"

    def __init__(
        self,
        llm: LLMClient,
        *,
        model: str | None = None,
        max_tokens: int = 8000,
        system_prompt: str | None = None,
    ):
        self.llm = llm
        self.model = model or getattr(llm, "default_model", "") or ""
        self.max_tokens = max_tokens
        self.system_prompt = system_prompt or PROMPT_PATH.read_text(encoding="utf-8")

    def run(
        self,
        book: Book,
        paragraphs: list[Paragraph],
        entities: list[Entity],
    ) -> BiblePassResult:
        result = BiblePassResult(mode="live", model=self.model)
        for batch in _chunk(paragraphs):
            self._extract_batch(book, batch, entities, result, depth=0)
        return result

    def _extract_batch(
        self,
        book: Book,
        paragraphs: list[Paragraph],
        entities: list[Entity],
        result: BiblePassResult,
        depth: int,
    ) -> None:
        roster = roster_for("\n".join(p.text for p in paragraphs), entities)
        user = self._user_message(book, paragraphs, roster)
        try:
            chat = self.llm.chat(
                system=self.system_prompt,
                user=user,
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=0.1,
            )
        except (ModelTruncated, ModelEmptyResponse) as exc:
            result.tokens_in += exc.tokens_in
            result.tokens_out += exc.tokens_out
            if len(paragraphs) > 1 and depth < MAX_SPLIT_DEPTH:
                mid = len(paragraphs) // 2
                self._extract_batch(book, paragraphs[:mid], entities, result, depth + 1)
                self._extract_batch(book, paragraphs[mid:], entities, result, depth + 1)
                return
            raise LLMError(
                f"{self.model or 'the model'} ran out of output tokens while extracting facts. "
                f"Increase Max output tokens (this run used {self.max_tokens}). Underlying: {exc}"
            ) from exc

        result.tokens_in += chat.tokens_in
        result.tokens_out += chat.tokens_out
        try:
            parsed = BibleExtraction.model_validate(extract_json(chat.text))
        except (ValueError, ValidationError) as exc:
            # one repair attempt, with the parser's complaint fed back
            retry = self.llm.chat(
                system=self.system_prompt,
                user=(
                    user
                    + "\n\nYour previous response could not be parsed. Error:\n"
                    + str(exc)[:500]
                    + "\nReturn ONLY the JSON object described above."
                ),
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=0.1,
            )
            result.tokens_in += retry.tokens_in
            result.tokens_out += retry.tokens_out
            try:
                parsed = BibleExtraction.model_validate(extract_json(retry.text))
            except (ValueError, ValidationError) as second:
                raise LLMError(f"archivist returned unusable output twice: {second}") from second
        result.extraction.entities.extend(parsed.entities)
        result.extraction.claims.extend(parsed.claims)
        if parsed.notes:
            result.extraction.notes = (result.extraction.notes + " " + parsed.notes).strip()

    def _user_message(
        self, book: Book, paragraphs: list[Paragraph], roster: list[Entity]
    ) -> str:
        parts = [f"<manuscript>\n  <title>{_cdata(book.title)}</title>\n</manuscript>"]
        if roster:
            lines = []
            for ent in roster:
                alias = f"; aliases: {', '.join(ent.aliases)}" if ent.aliases else ""
                lines.append(f"  <entity kind=\"{ent.kind}\">{_cdata(ent.name)}{_cdata(alias)}</entity>")
            parts.append(
                "<known_entities>\n"
                "  Use these canonical names. Do not create a new entity for an alias.\n"
                + "\n".join(lines)
                + "\n</known_entities>"
            )
        body = "\n".join(
            f'  <paragraph id="{p.id}">{_cdata(p.text)}</paragraph>' for p in paragraphs
        )
        parts.append(f"<paragraphs>\n{body}\n</paragraphs>")
        parts.append(
            "Return only the JSON object with `entities`, `claims`, and `notes`. "
            "If there are no durable facts, return empty arrays."
        )
        return "\n".join(parts)


def _chunk(paragraphs: list[Paragraph], max_chars: int = MAX_BATCH_CHARS) -> list[list[Paragraph]]:
    usable = [p for p in paragraphs if p.kind == "body" and p.editable and p.text.strip()]
    batches: list[list[Paragraph]] = []
    current: list[Paragraph] = []
    size = 0
    for p in usable:
        if current and (size + len(p.text) > max_chars or p.chapter_seq != current[0].chapter_seq):
            batches.append(current)
            current, size = [], 0
        current.append(p)
        size += len(p.text)
    if current:
        batches.append(current)
    return batches


# --- deterministic stand-in for demos/tests ---------------------------------

EYES_RE = re.compile(r"\b([A-Z][a-z]+) had (grey|green|blue|brown|hazel|black) eyes\b")
AGE_RE = re.compile(r"\b([A-Z][a-z]+) was (thirty|forty|fifty|sixty|seventy|\d+) years old\b")
JOB_RE = re.compile(r"\b([A-Z][a-z]+) worked as (?:a|an) ([a-z ]+?)(?:[.,;])")


class StubArchivist:
    """Regex extraction of three fact types. A fixture, not an archivist."""

    mode = "stub"
    model = "stub"

    def run(
        self,
        book: Book,
        paragraphs: list[Paragraph],
        entities: list[Entity],
    ) -> BiblePassResult:
        result = BiblePassResult(mode="stub", model="stub")
        for p in paragraphs:
            if p.kind != "body" or not p.editable:
                continue
            for regex, predicate, confidence in (
                (EYES_RE, "eye_color", 0.85),
                (AGE_RE, "age", 0.85),
                (JOB_RE, "occupation", 0.7),
            ):
                for match in regex.finditer(p.text):
                    name = match.group(1)
                    value = match.group(2).strip()
                    if not value:
                        continue
                    result.extraction.entities.append(
                        ExtractedEntity(name=name, kind="character", aliases=[])
                    )
                    result.extraction.claims.append(
                        ExtractedClaim(
                            paragraph_id=p.id,
                            subject=name,
                            predicate=predicate,
                            value=value,
                            quote=match.group(0),
                            confidence=confidence,
                        )
                    )
        result.extraction.notes = "stub archivist: eye colour, age, occupation only"
        return result
