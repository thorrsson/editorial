"""Continuity checking against the canonical story bible."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from ..models import Book, Claim, Entity, Paragraph
from .llm import ChatResult, LLMClient, LLMError, ModelEmptyResponse, ModelTruncated, extract_json

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "continuity.v1.md"

COLORS = {"grey", "gray", "green", "blue", "brown", "hazel", "black", "amber", "violet"}
MAX_SPLIT_DEPTH = 2


class FlagDraft(BaseModel):
    entity: str
    predicate: str
    expected: str = ""
    found: str
    quote: str
    paragraph_id: str = ""
    severity: str = "medium"
    note: str = ""


class CheckerOutput(BaseModel):
    flags: list[FlagDraft] = Field(default_factory=list)
    notes: str = ""


@dataclass
class CheckerResult:
    flags: list[FlagDraft] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    notes: str = ""


def _cdata(text: str) -> str:
    return "<![CDATA[" + text.replace("]]>", "]] >") + "]]>"


def _norm(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", (value or "").lower()).strip()


class ContinuityChecker:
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

    def check(
        self,
        book: Book,
        paragraphs: list[Paragraph],
        claims: list[Claim],
        entities: list[Entity],
    ) -> CheckerResult:
        result = CheckerResult()
        for batch in _chunks(paragraphs):
            self._check_batch(book, batch, claims, entities, result, depth=0)
        return result

    def _check_batch(
        self,
        book: Book,
        paragraphs: list[Paragraph],
        claims: list[Claim],
        entities: list[Entity],
        result: CheckerResult,
        depth: int,
    ) -> None:
        user = self._user_message(book, paragraphs, claims)
        try:
            chat = self.llm.chat(
                system=self.system_prompt,
                user=user,
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=0.0,
            )
        except (ModelTruncated, ModelEmptyResponse) as exc:
            result.tokens_in += exc.tokens_in
            result.tokens_out += exc.tokens_out
            if len(paragraphs) > 1 and depth < MAX_SPLIT_DEPTH:
                mid = len(paragraphs) // 2
                self._check_batch(book, paragraphs[:mid], claims, entities, result, depth + 1)
                self._check_batch(book, paragraphs[mid:], claims, entities, result, depth + 1)
                return
            raise LLMError(
                f"{self.model or 'the model'} ran out of output tokens during the continuity "
                f"check. Increase Max output tokens (this run used {self.max_tokens})."
            ) from exc

        result.tokens_in += chat.tokens_in
        result.tokens_out += chat.tokens_out
        try:
            parsed = CheckerOutput.model_validate(extract_json(chat.text))
        except (ValueError, ValidationError) as exc:
            retry = self.llm.chat(
                system=self.system_prompt,
                user=user + f"\n\nParse error: {str(exc)[:400]}. Return only the JSON object.",
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=0.0,
            )
            result.tokens_in += retry.tokens_in
            result.tokens_out += retry.tokens_out
            parsed = CheckerOutput.model_validate(extract_json(retry.text))
        result.flags.extend(parsed.flags)
        if parsed.notes:
            result.notes = (result.notes + " " + parsed.notes).strip()

    def _user_message(self, book: Book, paragraphs: list[Paragraph], claims: list[Claim]) -> str:
        parts = [f"<manuscript><title>{_cdata(book.title)}</title></manuscript>"]
        # Only send facts about entities present in these passages. A 200k-word
        # book has more claims than fit in a prompt, and unrelated facts are noise.
        haystack = "\n".join(p.text for p in paragraphs).lower()
        relevant = [c for c in claims if c.subject and c.subject.lower() in haystack]
        selected = (relevant or claims)[:250]
        facts = "\n".join(
            f"  <fact entity={_cdata(c.subject)} predicate=\"{c.predicate}\" "
            f"chapter=\"{c.chapter_seq}\">{_cdata(c.value)}</fact>"
            for c in selected
        )
        parts.append(f"<canonical_facts>\n{facts}\n</canonical_facts>")
        body = "\n".join(
            f'  <paragraph id="{p.id}" chapter="{p.chapter_seq}">{_cdata(p.text)}</paragraph>'
            for p in paragraphs
        )
        parts.append(f"<passages>\n{body}\n</passages>")
        parts.append("Return only the JSON object with `flags` and `notes`.")
        return "\n".join(parts)


class StubContinuityChecker:
    """Deterministic checks for colour, age, and occupation. Fixture only."""

    mode = "stub"
    model = "stub"

    def check(
        self,
        book: Book,
        paragraphs: list[Paragraph],
        claims: list[Claim],
        entities: list[Entity],
    ) -> CheckerResult:
        aliases = {
            ent.id: [ent.name, *ent.aliases] for ent in entities
        }
        result = CheckerResult(notes="stub continuity: colour, age, occupation only")
        seen: set[tuple[str, str, str]] = set()

        for claim in claims:
            if claim.predicate not in {"eye_color", "hair_color", "age", "occupation"}:
                continue
            names = aliases.get(claim.entity_id, [claim.subject])
            for paragraph in paragraphs:
                for sentence in _sentences(paragraph.text):
                    if not any(n and n.lower() in sentence.lower() for n in names):
                        continue
                    found = _find_value(claim.predicate, sentence)
                    if not found or _norm(found) == _norm(claim.value):
                        continue
                    key = (paragraph.id, claim.predicate, _norm(found))
                    if key in seen:
                        continue
                    seen.add(key)
                    result.flags.append(
                        FlagDraft(
                            entity=claim.subject,
                            predicate=claim.predicate,
                            expected=claim.value,
                            found=found,
                            quote=sentence[:400],
                            paragraph_id=paragraph.id,
                            severity="high" if claim.predicate in ("eye_color", "hair_color") else "medium",
                            note=f"canonical {claim.predicate} is {claim.value!r} (chapter {claim.chapter_seq})",
                        )
                    )
        return result


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]


def _find_value(predicate: str, sentence: str) -> str:
    if predicate in ("eye_color", "hair_color"):
        cue = "eyes" if predicate == "eye_color" else "hair"
        match = re.search(rf"\b([A-Za-z]+)\s+{cue}\b", sentence)
        if match and match.group(1).lower() in COLORS:
            return match.group(1)
        return ""
    if predicate == "age":
        match = re.search(r"\b(\w+)\s+years old\b", sentence)
        return match.group(1) if match else ""
    if predicate == "occupation":
        match = re.search(r"\bworked as (?:a|an) ([a-z ]+?)(?:[.,;]|$)", sentence)
        return match.group(1).strip() if match else ""
    return ""


def _chunks(paragraphs: list[Paragraph], size: int = 8) -> list[list[Paragraph]]:
    return [paragraphs[i : i + size] for i in range(0, len(paragraphs), size)]
