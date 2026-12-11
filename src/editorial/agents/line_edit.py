"""The line-edit pass.

Batching matters: the model sees a handful of target paragraphs plus one
paragraph of context on each side, never the whole chapter. That keeps prompts
cheap, keeps attention on the sentences being edited, and makes a 200k-word
book just a longer loop.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

from pydantic import ValidationError

from ..models import Book, Edit, EditProposal, LineEditResult, Paragraph
from .llm import (
    ChatResult,
    LLMClient,
    LLMError,
    ModelEmptyResponse,
    ModelTruncated,
    extract_json,
)

PROMPT_PATH = Path(__file__).resolve().parent.parent / "prompts" / "line_edit.v1.md"

MAX_BATCH_CHARS = 6000
MAX_CONTEXT_CHARS = 1200
MAX_SPLIT_DEPTH = 3


@dataclass
class EditPassResult:
    proposals: list[EditProposal] = field(default_factory=list)
    notes: str = ""
    tokens_in: int = 0
    tokens_out: int = 0
    model: str = ""
    mode: str = "stub"


@dataclass
class Batch:
    chapter_title: str
    targets: list[Paragraph]
    before: Paragraph | None = None
    after: Paragraph | None = None


def build_batches(
    paragraphs: list[Paragraph], *, chapter_seq: int | None = None, max_chars: int = MAX_BATCH_CHARS
) -> list[Batch]:
    usable = [p for p in paragraphs if p.kind == "body"]
    if chapter_seq is not None:
        usable = [p for p in usable if p.chapter_seq == chapter_seq]

    batches: list[Batch] = []
    i = 0
    n = len(usable)
    while i < n:
        chunk: list[Paragraph] = []
        size = 0
        while i < n:
            p = usable[i]
            if chunk and size + len(p.text) > max_chars:
                break
            if chunk and (
                p.chapter_seq != chunk[0].chapter_seq or p.scene_seq != chunk[0].scene_seq
            ):
                break
            chunk.append(p)
            size += len(p.text)
            i += 1
        if not chunk:
            break
        first, last = chunk[0], chunk[-1]
        chapter_all = [p for p in paragraphs if p.chapter_seq == first.chapter_seq]
        first_pos = chapter_all.index(first)
        last_pos = chapter_all.index(last)
        before = chapter_all[first_pos - 1] if first_pos > 0 else None
        after = chapter_all[last_pos + 1] if last_pos + 1 < len(chapter_all) else None
        batches.append(
            Batch(chapter_title=first.chapter_title, targets=chunk, before=before, after=after)
        )
    return batches


def _cdata(text: str) -> str:
    return "<![CDATA[" + text.replace("]]>", "]] >") + "]]>"


def _clip(text: str, limit: int = MAX_CONTEXT_CHARS) -> str:
    return text if len(text) <= limit else text[:limit] + " […]"


class LineEditor:
    """LLM-backed line editor."""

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
        self.mode = "live"

    def run(
        self,
        book: Book,
        paragraphs: list[Paragraph],
        *,
        chapter_seq: int | None = None,
        recent_rejections: list[Edit] | None = None,
        on_batch: Callable[[list[EditProposal]], None] | None = None,
    ) -> EditPassResult:
        result = EditPassResult(mode=self.mode, model=self.model)
        notes: list[str] = []

        try:
            for batch in build_batches(paragraphs, chapter_seq=chapter_seq):
                targets = [p for p in batch.targets if p.editable]
                if not targets:
                    continue
                self._edit_batch(book, batch, targets, result, notes, recent_rejections or [], on_batch=on_batch)
        except LLMError as exc:
            # keep the cost of a failed run visible rather than reporting zero tokens
            exc.tokens_in = result.tokens_in
            exc.tokens_out = result.tokens_out
            raise

        result.notes = " ".join(dict.fromkeys(notes))[:800]
        return result

    def _edit_batch(
        self,
        book: Book,
        batch: Batch,
        targets: list[Paragraph],
        result: EditPassResult,
        notes: list[str],
        recent_rejections: list[Edit],
        depth: int = 0,
        on_batch: Callable[[list[EditProposal]], None] | None = None,
    ) -> None:
        """Edit one batch, splitting it if the model runs out of output budget.

        Reasoning models spend completion tokens on `reasoning_content`. A batch
        that is too large for the budget returns no answer at all. Halving the
        batch is the reliable fix: fewer paragraphs means less deliberation.
        """
        user = self._user_message(book, batch, targets, recent_rejections)
        try:
            parsed, tin, tout = self._call(user)
        except (ModelTruncated, ModelEmptyResponse) as exc:
            result.tokens_in += exc.tokens_in
            result.tokens_out += exc.tokens_out
            if len(targets) > 1 and depth < MAX_SPLIT_DEPTH:
                mid = len(targets) // 2
                left = Batch(batch.chapter_title, targets[:mid], batch.before, targets[mid])
                right = Batch(batch.chapter_title, targets[mid:], targets[mid - 1], batch.after)
                self._edit_batch(book, left, targets[:mid], result, notes, recent_rejections, depth + 1, on_batch)
                self._edit_batch(book, right, targets[mid:], result, notes, recent_rejections, depth + 1, on_batch)
                return
            if len(targets) == 1:
                raise LLMError(
                    f"{self.model or 'the model'} could not finish a single paragraph without "
                    f"running out of output tokens. Increase 'Max output tokens' in Settings "
                    f"(this run used {self.max_tokens}); if it is already high, this provider is "
                    f"not suitable for line editing at this batch size. Underlying: {exc}"
                ) from exc
            raise

        result.tokens_in += tin
        result.tokens_out += tout
        allowed = {p.id for p in targets}
        accepted = [prop for prop in parsed.edits if prop.paragraph_id in allowed]
        result.proposals.extend(accepted)
        if on_batch is not None and accepted:
            on_batch(accepted)
        if parsed.notes:
            notes.append(parsed.notes.strip())

    def _call(self, user: str) -> tuple[LineEditResult, int, int]:
        attempt_msg = user
        last_error = ""
        tokens_in = tokens_out = 0
        for _ in range(2):
            chat: ChatResult = self.llm.chat(
                system=self.system_prompt,
                user=attempt_msg,
                model=self.model,
                max_tokens=self.max_tokens,
                temperature=0.2,
            )
            tokens_in += chat.tokens_in
            tokens_out += chat.tokens_out
            try:
                data = extract_json(chat.text)
                return LineEditResult.model_validate(data), tokens_in, tokens_out
            except (ValueError, ValidationError) as exc:
                last_error = str(exc)[:600]
                attempt_msg = (
                    user
                    + "\n\nYour previous response could not be parsed. Error:\n"
                    + last_error
                    + "\nReturn ONLY the JSON object described above."
                )
        raise LLMError(
            f"line editor returned unusable output twice: {last_error}",
            tokens_in=tokens_in,
            tokens_out=tokens_out,
        )

    def _user_message(
        self,
        book: Book,
        batch: Batch,
        targets: list[Paragraph],
        recent_rejections: list[Edit],
    ) -> str:
        parts: list[str] = []
        parts.append(f"<manuscript>\n  <title>{_cdata(book.title)}</title>")
        if book.author:
            parts.append(f"  <author>{_cdata(book.author)}</author>")
        parts.append(f"  <chapter>{_cdata(batch.chapter_title)}</chapter>\n</manuscript>")

        if book.style_sheet.strip():
            parts.append(f"<style_sheet>\n{_cdata(book.style_sheet.strip())}\n</style_sheet>")

        if book.voice_samples:
            samples = "\n".join(f"  <sample>{_cdata(s)}</sample>" for s in book.voice_samples[:5])
            parts.append(
                "<voice_samples>\n"
                "  The author's voice. Match this register; do not smooth it out.\n"
                f"{samples}\n</voice_samples>"
            )

        context: list[str] = []
        if batch.before is not None and batch.before.text.strip():
            context.append(
                f'  <paragraph id="{batch.before.id}" role="context">'
                f"{_cdata(_clip(batch.before.text))}</paragraph>"
            )
        if batch.after is not None and batch.after.text.strip():
            context.append(
                f'  <paragraph id="{batch.after.id}" role="context">'
                f"{_cdata(_clip(batch.after.text))}</paragraph>"
            )
        if context:
            parts.append(
                "<context>\n  Read-only. Do not edit, do not return these IDs.\n"
                + "\n".join(context)
                + "\n</context>"
            )

        body = "\n".join(
            f'  <paragraph id="{p.id}">{_cdata(p.text)}</paragraph>' for p in targets
        )
        parts.append(f"<targets>\n{body}\n</targets>")

        if recent_rejections:
            lines = "\n".join(
                f"  <rejected>{_cdata(e.original)} -> {_cdata(e.replacement)}"
                f" (editor rejected: {_cdata(e.status_reason or 'no reason given')})</rejected>"
                for e in recent_rejections[-10:]
            )
            parts.append(
                "<recently_rejected>\n  This editor rejected these proposals for this book. "
                "Do not repeat them or make the same kind of change.\n"
                f"{lines}\n</recently_rejected>"
            )

        parts.append(
            "Return only the JSON object with `edits` and `notes`. "
            "If these paragraphs need no changes, return `{\"edits\": [], \"notes\": \"\"}`."
        )
        return "\n".join(parts)


IDEMPOTENT_RULES = [
    ("in order to ", "to ", "line", "'in order to' is wordier than 'to'"),
    ("due to the fact that ", "because ", "line", "nominal construction; 'because' is direct"),
    ("at this point in time", "now", "line", "five words for 'now'"),
    ("At this point in time", "Now", "line", "five words for 'now'"),
    ("utilize", "use", "line", "'utilize' where 'use' is meant"),
    (" very ", " ", "line", "intensifier adds no meaning"),
    ("  ", " ", "copy", "double space"),
]


class StubLineEditor:
    """Deterministic stand-in for the LLM.

    It exists so the ingest -> edit -> export -> review loop can be exercised
    end to end without a model key, and so tests have stable expected output.
    It is a plumbing fixture, not an editorial opinion.
    """

    mode = "stub"

    def run(
        self,
        book: Book,
        paragraphs: list[Paragraph],
        *,
        chapter_seq: int | None = None,
        recent_rejections: list[Edit] | None = None,
        on_batch: Callable[[list[EditProposal]], None] | None = None,
    ) -> EditPassResult:
        result = EditPassResult(
            mode="stub",
            model="stub",
            notes="Stub editor: mechanical substitutions only. Wire a model for real edits.",
        )
        for para in paragraphs:
            if para.kind != "body" or not para.editable:
                continue
            if chapter_seq is not None and para.chapter_seq != chapter_seq:
                continue
            made = 0
            for find, replace, category, rationale in IDEMPOTENT_RULES:
                if made >= 2:
                    break
                if para.text.count(find) != 1:
                    continue
                if find == replace:
                    continue
                result.proposals.append(
                    EditProposal(
                        paragraph_id=para.id,
                        find=find,
                        replace=replace,
                        category=category,  # type: ignore[arg-type]
                        rationale=rationale,
                        confidence=0.75,
                    )
                )
                made += 1
        if on_batch is not None and result.proposals:
            on_batch(result.proposals)
        return result
