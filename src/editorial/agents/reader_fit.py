"""Reader-fit: a target reader's scored reaction to each chapter."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field, ValidationError

from ..models import Book, Paragraph
from .llm import ChatResult, LLMClient, LLMError, ModelEmptyResponse, ModelTruncated, extract_json

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "reader_fit.v1.md"


class PointDraft(BaseModel):
    quote: str
    why: str = ""


class FitDraft(BaseModel):
    engagement: int = 3
    clarity: int = 3
    tension: int = 3
    emotional_impact: int = 3
    hook: int = 3
    summary: str = ""
    confusion: list[PointDraft] = Field(default_factory=list)
    stop: list[PointDraft] = Field(default_factory=list)
    notes: str = ""


@dataclass
class FitResult:
    draft: FitDraft
    tokens_in: int = 0
    tokens_out: int = 0


def _cdata(text: str) -> str:
    return "<![CDATA[" + text.replace("]]>", "]] >") + "]]>"


class ReaderFit:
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

    def measure(
        self, book: Book, paragraphs: list[Paragraph], audience: str
    ) -> FitResult:
        user = self._user_message(book, paragraphs, audience)
        try:
            chat = self.llm.chat(
                system=self.system_prompt,
                user=user,
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=0.4,
            )
        except (ModelTruncated, ModelEmptyResponse) as exc:
            raise LLMError(
                f"{self.model or 'the model'} could not complete the reader report "
                f"(max output tokens: {self.max_tokens}). Underlying: {exc}",
                tokens_in=exc.tokens_in,
                tokens_out=exc.tokens_out,
            ) from exc

        try:
            draft = FitDraft.model_validate(extract_json(chat.text))
            tin, tout = chat.tokens_in, chat.tokens_out
        except (ValueError, ValidationError) as exc:
            retry = self.llm.chat(
                system=self.system_prompt,
                user=user + f"\n\nParse error: {str(exc)[:400]}. Return only the JSON object.",
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=0.4,
            )
            draft = FitDraft.model_validate(extract_json(retry.text))
            tin, tout = chat.tokens_in + retry.tokens_in, chat.tokens_out + retry.tokens_out

        for name in ("engagement", "clarity", "tension", "emotional_impact", "hook"):
            setattr(draft, name, max(1, min(5, int(getattr(draft, name) or 3))))
        return FitResult(draft=draft, tokens_in=tin, tokens_out=tout)

    def _user_message(
        self, book: Book, paragraphs: list[Paragraph], audience: str
    ) -> str:
        body = "\n".join(
            f'  <paragraph id="{p.id}">{_cdata(p.text)}</paragraph>' for p in paragraphs
        )
        return (
            f"<manuscript><title>{_cdata(book.title)}</title>"
            f"<author>{_cdata(book.author)}</author></manuscript>\n"
            f"<audience>{_cdata(audience or 'a general adult reader')}</audience>\n"
            f"<chapter>\n{body}\n</chapter>\n"
            "Return only the JSON object described in the instructions."
        )


class StubReaderFit:
    """Heuristic stand-in. Deterministic, not a reader."""

    mode = "stub"
    model = "stub"

    def measure(
        self, book: Book, paragraphs: list[Paragraph], audience: str
    ) -> FitResult:
        text = "\n\n".join(p.text for p in paragraphs)
        sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+", text) if s.strip()]
        words = len(text.split())
        longest = max((len(s.split()) for s in sentences), default=0)

        engagement = 2 if words < 120 else 3 if words < 300 else 4
        clarity = 2 if longest > 45 else 4
        hook = 4 if sentences and sentences[-1].rstrip()[-1:] in "?!" else 3

        confusion: list[PointDraft] = []
        stop: list[PointDraft] = []
        if clarity <= 2 and sentences:
            long_sentence = max(sentences, key=lambda s: len(s.split()))
            confusion.append(
                PointDraft(quote=long_sentence[:300], why="The sentence runs long enough to lose the thread.")
            )
        if words < 120 and sentences:
            stop.append(
                PointDraft(
                    quote=sentences[-1][:300],
                    why="The chapter ends before a scene can take hold; I would stop here.",
                )
            )

        return FitResult(
            draft=FitDraft(
                engagement=engagement,
                clarity=clarity,
                tension=3,
                emotional_impact=3,
                hook=hook,
                summary=(
                    f"Stub read: {words} words, {len(sentences)} sentences, "
                    f"longest sentence {longest} words. Not a real reader reaction."
                ),
                confusion=confusion,
                stop=stop,
            )
        )
