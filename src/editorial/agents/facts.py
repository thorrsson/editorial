"""Extraction of checkable factual assertions for non-fiction."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from ..models import Book, Paragraph
from .llm import ChatResult, LLMClient, LLMError, ModelEmptyResponse, ModelTruncated, extract_json

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "facts.v1.md"

FACT_KINDS = {"number", "date", "name", "quote", "causal", "other"}


class FactDraft(BaseModel):
    quote: str
    statement: str
    kind: str = "other"
    confidence: float = 0.7


class FactsOutput(BaseModel):
    claims: list[FactDraft] = Field(default_factory=list)
    notes: str = ""


@dataclass
class FactsResult:
    claims: list[FactDraft] = field(default_factory=list)
    tokens_in: int = 0
    tokens_out: int = 0
    notes: str = ""


def _cdata(text: str) -> str:
    return "<![CDATA[" + text.replace("]]>", "]] >") + "]]>"


class FactExtractor:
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

    def extract(self, book: Book, paragraphs: list[Paragraph]) -> FactsResult:
        user = self._user_message(book, paragraphs)
        try:
            chat = self.llm.chat(
                system=self.system_prompt,
                user=user,
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=0.1,
            )
        except (ModelTruncated, ModelEmptyResponse) as exc:
            raise LLMError(
                f"{self.model or 'the model'} could not finish the claims extraction "
                f"(max output tokens: {self.max_tokens}). Underlying: {exc}",
                tokens_in=exc.tokens_in,
                tokens_out=exc.tokens_out,
            ) from exc

        try:
            parsed = FactsOutput.model_validate(extract_json(chat.text))
            tin, tout = chat.tokens_in, chat.tokens_out
        except (ValueError, ValidationError) as exc:
            retry = self.llm.chat(
                system=self.system_prompt,
                user=user + f"\n\nParse error: {str(exc)[:400]}. Return only the JSON object.",
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=0.1,
            )
            parsed = FactsOutput.model_validate(extract_json(retry.text))
            tin, tout = chat.tokens_in + retry.tokens_in, chat.tokens_out + retry.tokens_out

        return FactsResult(
            claims=[c for c in parsed.claims if c.quote.strip() and c.statement.strip()],
            tokens_in=tin,
            tokens_out=tout,
            notes=parsed.notes,
        )

    def _user_message(self, book: Book, paragraphs: list[Paragraph]) -> str:
        body = "\n".join(
            f'  <paragraph id="{p.id}">{_cdata(p.text)}</paragraph>' for p in paragraphs
        )
        return (
            f"<manuscript><title>{_cdata(book.title)}</title>"
            f"<author>{_cdata(book.author)}</author></manuscript>\n"
            f"<chapter>\n{body}\n</chapter>\n"
            "Return only the JSON object with `claims` and `notes`."
        )


YEAR_RE = re.compile(r"\b(1[0-9]{3}|20[0-9]{2})\b")
NUMBER_RE = re.compile(
    r"\b\d[\d,]*(?:\.\d+)?\s*"
    r"(?:%|percent|per cent|million|billion|thousand|tons?|tonnes?|kilograms?|kg|"
    r"kilometres?|kilometers?|km|miles?|metres?|meters?|years?|people|workers|pounds?|"
    r"shillings?|pence|dollars?)\b",
    re.IGNORECASE,
)
QUOTE_RE = re.compile(r"[\u201c\"]([^\u201d\"]{12,240})[\u201d\"]")
SPLIT_RE = re.compile(r"(?<=[.!?])\s+")


class StubFactExtractor:
    """Year/number/quote regexes. A fixture, not a fact-checker."""

    mode = "stub"
    model = "stub"

    def extract(self, book: Book, paragraphs: list[Paragraph]) -> FactsResult:
        claims: list[FactDraft] = []
        seen: set[str] = set()
        for paragraph in paragraphs:
            for sentence in SPLIT_RE.split(paragraph.text):
                sentence = sentence.strip()
                if len(sentence) < 12:
                    continue
                kind = None
                if YEAR_RE.search(sentence):
                    kind = "date"
                elif NUMBER_RE.search(sentence):
                    kind = "number"
                elif QUOTE_RE.search(sentence):
                    kind = "quote"
                if kind is None:
                    continue
                key = re.sub(r"[^a-z0-9]+", " ", sentence.lower()).strip()
                if key in seen:
                    continue
                seen.add(key)
                claims.append(
                    FactDraft(
                        quote=sentence[:500],
                        statement=sentence[:400],
                        kind=kind,
                        confidence=0.8,
                    )
                )
                if len(claims) >= 80:
                    break
        return FactsResult(
            claims=claims,
            notes="stub extractor: years, numbers, and quotations only",
        )
