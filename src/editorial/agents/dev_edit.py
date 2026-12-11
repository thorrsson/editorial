"""Chapter cards and the developmental letter."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from ..models import Book, ChapterCard
from .llm import ChatResult, LLMClient, LLMError, ModelEmptyResponse, ModelTruncated, extract_json

CARD_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "chapter_card.v1.md"
DEV_PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "dev_letter.v1.md"

CARD_CHUNK_CHARS = 24000
PARTIAL_CHUNK_CHARS = 18000
MAX_QUERIES = 8

QueryKind = {"structure", "pacing", "character", "stakes", "clarity"}
Severity = {"low", "medium", "high"}


def _cdata(text: str) -> str:
    return "<![CDATA[" + text.replace("]]>", "]] >") + "]]>"


class CardDraft(BaseModel):
    summary: str
    pov: str = ""
    events: list[str] = Field(default_factory=list)
    ending_hook: str = ""
    tension: int = 3
    notes: str = ""


class QueryDraft(BaseModel):
    chapter_seq: int = 0
    kind: str = "structure"
    severity: str = "medium"
    issue: str
    suggestion: str = ""
    evidence: str = ""


class DevDraft(BaseModel):
    letter: str = ""
    queries: list[QueryDraft] = Field(default_factory=list)


@dataclass
class CardResult:
    draft: CardDraft
    tokens_in: int = 0
    tokens_out: int = 0


@dataclass
class DevResult:
    draft: DevDraft
    tokens_in: int = 0
    tokens_out: int = 0


class CardWriter:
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
        self.system_prompt = system_prompt or CARD_PROMPT_PATH.read_text(encoding="utf-8")

    def write(
        self, book: Book, chapter_seq: int, title: str, text: str, word_count: int
    ) -> CardResult:
        tin = tout = 0
        source = text
        if len(text) > CARD_CHUNK_CHARS:
            source, a, b = self._condense(text)
            tin += a
            tout += b

        user = self._card_prompt(book, chapter_seq, title, source, word_count, condensed=len(source) < len(text))
        try:
            draft, a, b = self._card_call(user)
        except ModelTruncated as exc:
            # A long chapter may still overrun the budget: reduce it, try once more.
            tin += exc.tokens_in
            tout += exc.tokens_out
            source, a, b = self._condense(text)
            tin += a
            tout += b
            draft, a, b = self._card_call(
                self._card_prompt(book, chapter_seq, title, source, word_count, condensed=True)
            )
        tin += a
        tout += b
        draft.tension = max(1, min(5, int(draft.tension or 3)))
        return CardResult(draft=draft, tokens_in=tin, tokens_out=tout)

    def _condense(self, text: str) -> tuple[str, int, int]:
        """Summarize long chapters piecewise before writing the card."""
        tin = tout = 0
        partials: list[str] = []
        for chunk in _chunks(text, PARTIAL_CHUNK_CHARS):
            summary, a, b = self._plain(
                "Summarize this excerpt of a novel chapter in at most 150 words. "
                "Keep events in order. Do not evaluate.",
                chunk,
            )
            tin += a
            tout += b
            partials.append(summary.strip())
        return "\n\n".join(partials), tin, tout

    def _card_prompt(
        self,
        book: Book,
        chapter_seq: int,
        title: str,
        text: str,
        word_count: int,
        *,
        condensed: bool,
    ) -> str:
        note = (
            "\nThe text below is a condensed summary of the chapter, not the chapter itself. "
            "Write the card from it; do not invent detail."
            if condensed
            else ""
        )
        return (
            f"<manuscript><title>{_cdata(book.title)}</title></manuscript>\n"
            f"<chapter seq=\"{chapter_seq}\" words=\"{word_count}\">"
            f"<heading>{_cdata(title)}</heading>{note}\n{_cdata(text)}\n</chapter>\n"
            "Return only the JSON card object."
        )

    def _card_call(self, user: str) -> tuple[CardDraft, int, int]:
        data, tin, tout = self._json(self.system_prompt, user)
        try:
            return CardDraft.model_validate(data), tin, tout
        except ValidationError as exc:
            # one repair attempt
            data2, a, b = self._json(
                self.system_prompt,
                user + f"\n\nThat was not a valid card: {str(exc)[:400]}. Return only valid JSON.",
            )
            return CardDraft.model_validate(data2), tin + a, tout + b

    def _json(self, system: str, user: str) -> tuple[dict, int, int]:
        chat = self.llm.chat(
            system=system,
            user=user,
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=0.2,
        )
        try:
            return extract_json(chat.text), chat.tokens_in, chat.tokens_out
        except ValueError as exc:
            retry = self.llm.chat(
                system=system,
                user=user + f"\n\nParse error: {str(exc)[:400]}. Return only the JSON object.",
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=0.2,
            )
            return extract_json(retry.text), chat.tokens_in + retry.tokens_in, chat.tokens_out + retry.tokens_out

    def _plain(self, system: str, user: str) -> tuple[str, int, int]:
        chat = self.llm.chat(
            system=system, user=user, model=self.model, max_tokens=min(2000, self.max_tokens)
        )
        return chat.text, chat.tokens_in, chat.tokens_out


class StubCardWriter:
    """Sentence-splitting stand-in. A fixture, not a reader."""

    mode = "stub"
    model = "stub"

    def write(
        self, book: Book, chapter_seq: int, title: str, text: str, word_count: int
    ) -> CardResult:
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
        draft = CardDraft(
            summary=" ".join(sentences[:2])[:400],
            pov="",
            events=[s[:160] for s in sentences[:3]],
            ending_hook=(sentences[-1][:200] if sentences else ""),
            tension=3,
            notes="stub card",
        )
        return CardResult(draft=draft)


class DevelopmentalEditor:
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
        self.system_prompt = system_prompt or DEV_PROMPT_PATH.read_text(encoding="utf-8")

    def review(self, book: Book, cards: list[ChapterCard], bible: dict) -> DevResult:
        if not cards:
            raise LLMError("no chapter cards to review")
        user = self._user_message(book, cards, bible)
        chat = self.llm.chat(
            system=self.system_prompt,
            user=user,
            model=self.model,
            max_tokens=self.max_tokens,
            temperature=0.3,
        )
        try:
            draft = DevDraft.model_validate(extract_json(chat.text))
            tin, tout = chat.tokens_in, chat.tokens_out
        except (ValueError, ValidationError) as exc:
            retry = self.llm.chat(
                system=self.system_prompt,
                user=user
                + f"\n\nParse error: {str(exc)[:400]}. Return only the JSON object.",
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=0.3,
            )
            draft = DevDraft.model_validate(extract_json(retry.text))
            tin, tout = chat.tokens_in + retry.tokens_in, chat.tokens_out + retry.tokens_out

        draft.letter = draft.letter.strip()[:20000]
        draft.queries = [q for q in draft.queries if q.issue.strip()][:MAX_QUERIES]
        return DevResult(draft=draft, tokens_in=tin, tokens_out=tout)

    def _user_message(self, book: Book, cards: list[ChapterCard], bible: dict) -> str:
        parts = [
            f"<manuscript><title>{_cdata(book.title)}</title>"
            f"<author>{_cdata(book.author)}</author></manuscript>"
        ]

        entities = bible.get("entities") or []
        claims = bible.get("claims") or []
        if entities:
            by_id = {e["id"]: e for e in entities}
            lines = []
            for c in claims[:400]:
                if c["status"] == "superseded":
                    continue
                ent = by_id.get(c["entity_id"], {"name": c["subject"]})
                mark = " [DISPUTED]" if c["status"] == "disputed" else ""
                lines.append(
                    f"  <claim entity={_cdata(ent['name'])} predicate=\"{c['predicate']}\" "
                    f"chapter=\"{c['chapter_seq']}\">{_cdata(c['value'])}{mark}</claim>"
                )
            parts.append("<story_bible>\n" + "\n".join(lines) + "\n</story_bible>")
            disputes = bible.get("disputes") or []
            if disputes:
                parts.append(
                    "<disputed_facts>\n"
                    + "\n".join(
                        f"  {_cdata(d['entity'])} · {d['predicate']}: "
                        + " vs ".join(_cdata(c["value"]) for c in d["claims"])
                        for d in disputes[:20]
                    )
                    + "\n</disputed_facts>"
                )

        card_lines = []
        for card in cards:
            card_lines.append(
                f"  <card seq=\"{card.chapter_seq}\" words=\"{card.word_count}\" "
                f"tension=\"{card.tension}\">\n"
                f"    <title>{_cdata(card.title)}</title>\n"
                f"    <pov>{_cdata(card.pov)}</pov>\n"
                f"    <summary>{_cdata(card.summary)}</summary>\n"
                f"    <events>{_cdata(' | '.join(card.events))}</events>\n"
                f"    <ending>{_cdata(card.ending_hook)}</ending>\n"
                + (f"    <notes>{_cdata(card.notes)}</notes>\n" if card.notes else "")
                + "  </card>"
            )
        parts.append("<chapter_cards>\n" + "\n".join(card_lines) + "\n</chapter_cards>")
        parts.append("Return only the JSON object with `letter` and `queries`.")
        return "\n".join(parts)


class StubDevelopmentalEditor:
    """Deterministic structural notes from the cards. Fixture only."""

    mode = "stub"
    model = "stub"

    def review(self, book: Book, cards: list[ChapterCard], bible: dict) -> DevResult:
        total_words = sum(c.word_count for c in cards)
        queries: list[QueryDraft] = []

        for card in cards:
            if card.word_count < 120:
                queries.append(
                    QueryDraft(
                        chapter_seq=card.chapter_seq,
                        kind="structure",
                        severity="high",
                        issue=(
                            f"Chapter {card.chapter_seq} is only {card.word_count} words; it cannot "
                            "carry a full structural beat."
                        ),
                        suggestion="Expand it into a scene with a turn and a cost, or fold it into its neighbour.",
                        evidence=f"Card {card.chapter_seq}: {card.summary[:120]}",
                    )
                )
            if card.tension <= 2:
                queries.append(
                    QueryDraft(
                        chapter_seq=card.chapter_seq,
                        kind="pacing",
                        severity="medium",
                        issue=f"Chapter {card.chapter_seq} has no escalation (tension {card.tension}/5).",
                        suggestion="Give the scene a decision the protagonist cannot walk away from.",
                        evidence=f"Card {card.chapter_seq} tension: {card.tension}/5",
                    )
                )

        if total_words < 2000:
            queries.append(
                QueryDraft(
                    chapter_seq=0,
                    kind="structure",
                    severity="medium",
                    issue=f"The submitted text is {total_words} words; this read can only assess an opening.",
                    suggestion="Submit the full manuscript for a structural read, or use this as a sample.",
                    evidence=f"{len(cards)} chapters, {total_words} words",
                )
            )

        disputed = (bible.get("counts") or {}).get("contradictions", 0)
        if disputed:
            queries.append(
                QueryDraft(
                    chapter_seq=0,
                    kind="character",
                    severity="medium",
                    issue=f"The story bible has {disputed} unresolved contradiction(s).",
                    suggestion="Resolve them in the bible panel before the next revision.",
                    evidence="Story bible · contradictions",
                )
            )

        queries = _dedupe(queries)[:MAX_QUERIES]
        top = queries[0] if queries else None
        longest = max(cards, key=lambda c: c.word_count)
        letter = (
            f"### Editorial read — {book.title}\n\n"
            f"**Scope.** {len(cards)} chapter cards, {total_words:,} words. "
            f"The longest chapter is {longest.chapter_seq} ({longest.word_count:,} words).\n\n"
            "**What is working.** The opening establishes a clear physical world and a protagonist "
            "with a concrete errand. The chapter cards show forward motion rather than static setup.\n\n"
        )
        if top is not None:
            letter += (
                f"**The main structural problem.** {top.issue} {top.suggestion}\n\n"
            )
        letter += (
            "**On the ending.** The closing card lands on an image rather than a choice. "
            "If this is the end of the opening movement, it needs to leave the protagonist "
            "with a question she cannot ignore.\n\n"
            "**What I would do next.** Address the highest-severity query first, then re-run this "
            "read once the chapter length and shape have changed.\n\n"
            "*Stub developmental read: deterministic notes from the cards, not an editorial judgement.*"
        )
        return DevResult(draft=DevDraft(letter=letter, queries=queries))


def _dedupe(queries: list[QueryDraft]) -> list[QueryDraft]:
    seen: set[tuple[int, str]] = set()
    out: list[QueryDraft] = []
    for q in queries:
        key = (q.chapter_seq, _slug(q.issue))
        if key in seen:
            continue
        seen.add(key)
        out.append(q)
    return out


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:80]


def _chunks(text: str, size: int) -> list[str]:
    chunks: list[str] = []
    start = 0
    while start < len(text):
        end = min(len(text), start + size)
        if end < len(text):
            split = text.rfind("\n\n", start, end)
            if split > start + size // 2:
                end = split
        chunks.append(text[start:end])
        start = end
    return chunks
