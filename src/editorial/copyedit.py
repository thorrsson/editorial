"""Deterministic copy layer.

Mechanical fixes only: spacing, repeated words, repeated punctuation, a small
typo set, and spelling variants when the style sheet names British or American
English. No model call, no prose judgement.

Findings become ordinary `Edit` rows with category `copy`, so they go through
the same review gate and tracked-changes export as line edits.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass

from .develop import _chapters
from .edits import resolve_proposals
from .linting import LintFinding, LinterUnavailable, build_linters
from .models import EditProposal, Paragraph, Run, utcnow
from .storage import Store

CATEGORY = "copy"
REPEAT_ALLOWLIST = {"had had", "that that", "very very", "no no"}

BRITISH_FROM_AMERICAN = {
    "color": "colour",
    "realize": "realise",
    "organize": "organise",
    "recognize": "recognise",
    "apologize": "apologise",
    "analyze": "analyse",
    "paralyze": "paralyse",
    "center": "centre",
    "theater": "theatre",
    "defense": "defence",
    "traveled": "travelled",
    "canceled": "cancelled",
    "modeling": "modelling",
    "gray": "grey",
    "favorite": "favourite",
    "honor": "honour",
    "labor": "labour",
    "neighbor": "neighbour",
    "rumor": "rumour",
    "humor": "humour",
    "behavior": "behaviour",
    "catalog": "catalogue",
    "dialog": "dialogue",
}
AMERICAN_FROM_BRITISH = {v: k for k, v in BRITISH_FROM_AMERICAN.items()}


@dataclass
class CopyFinding:
    start: int
    end: int
    replace: str
    rule: str
    rationale: str
    confidence: float


def _unique(text: str, start: int, end: int, replacement: str) -> tuple[str, str] | None:
    """Expand a span until the quoted `find` is unique in the paragraph."""
    if start < 0 or end > len(text) or start >= end:
        return None
    original = text[start:end]
    if not original or original == replacement:
        return None
    find = original
    replace = replacement
    if text.count(find) != 1:
        for pad in range(1, 40):
            left = max(0, start - pad)
            right = min(len(text), end + pad)
            find = text[left:right]
            replace = text[left:start] + replacement + text[end:right]
            if text.count(find) == 1:
                return find, replace
        return None
    return find, replace


def spelling_direction(style_sheet: str) -> str | None:
    style = (style_sheet or "").lower()
    if "british" in style or "colour" in style or "-ise" in style:
        return "british"
    if "american" in style or "color" in style or "-ize" in style:
        return "american"
    return None


def scan_paragraph(text: str, style_sheet: str = "") -> list[CopyFinding]:
    findings: list[CopyFinding] = []

    for m in re.finditer(r"(?<=\S) {2,}(?=\S)", text):
        findings.append(
            CopyFinding(m.start(), m.end(), " ", "double_space", "double space", 0.95)
        )

    for m in re.finditer(r"[ \t]+([,.;:!?])", text):
        if text[m.end() : m.end() + 2] == "..":  # spaced ellipsis is a style choice
            continue
        findings.append(
            CopyFinding(
                m.start(),
                m.end(),
                m.group(1),
                "space_before_punctuation",
                "space before punctuation",
                0.95,
            )
        )

    for m in re.finditer(r"\b([A-Za-z]{2,})(\s+)\1\b", text, re.IGNORECASE):
        word = m.group(1)
        if f"{word} {word}".lower() in REPEAT_ALLOWLIST:
            continue
        findings.append(
            CopyFinding(
                m.start(2),
                m.end(),
                "",
                "repeated_word",
                f"repeated word “{word}”",
                0.8,
            )
        )

    for m in re.finditer(r"([!?])\1+", text):
        findings.append(
            CopyFinding(m.start(), m.end(), m.group(1), "repeated_punctuation", "repeated punctuation", 0.9)
        )

    for m in re.finditer(r"\.{4,}", text):
        findings.append(
            CopyFinding(m.start(), m.end(), "...", "ellipsis", "four or more periods", 0.9)
        )

    for m in re.finditer(r"\balot\b", text, re.IGNORECASE):
        replacement = "A lot" if m.group(0)[0].isupper() else "a lot"
        findings.append(
            CopyFinding(m.start(), m.end(), replacement, "alot", "“alot” is two words", 0.95)
        )

    direction = spelling_direction(style_sheet)
    if direction:
        mapping = BRITISH_FROM_AMERICAN if direction == "british" else AMERICAN_FROM_BRITISH
        for source, target in mapping.items():
            for m in re.finditer(rf"\b{re.escape(source)}\b", text):
                findings.append(
                    CopyFinding(
                        m.start(),
                        m.end(),
                        target,
                        "spelling_variant",
                        f"{direction.capitalize()} spelling: {source} → {target}",
                        0.85,
                    )
                )

    return findings


def _chapter_text(paragraphs: list[Paragraph]) -> tuple[str, list[tuple[Paragraph, int, int]]]:
    parts: list[str] = []
    spans: list[tuple[Paragraph, int, int]] = []
    offset = 0
    for paragraph in paragraphs:
        spans.append((paragraph, offset, offset + len(paragraph.text)))
        parts.append(paragraph.text)
        offset += len(paragraph.text) + 2
    return "\n\n".join(parts), spans


def _map_lint(
    finding: LintFinding,
    spans: list[tuple[Paragraph, int, int]],
    linter_name: str,
) -> EditProposal | None:
    for paragraph, start, end in spans:
        if start <= finding.start and finding.end <= end:
            local_start = finding.start - start
            local_end = finding.end - start
            unique = _unique(paragraph.text, local_start, local_end, finding.replacement)
            if unique is None:
                return None
            find, replace = unique
            reason = finding.message.strip() or finding.rule
            return EditProposal(
                paragraph_id=paragraph.id,
                find=find,
                replace=replace,
                category="copy",
                rationale=f"{linter_name}: {reason[:200]}",
                confidence=finding.confidence,
            )
    return None


def copyedit_book(
    store: Store,
    book_id: str,
    *,
    chapter_seq: int | None = None,
    run: Run | None = None,
    linters: list | None = None,
) -> Run:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    all_paragraphs = store.list_paragraphs(book_id)
    chapters = _chapters(all_paragraphs, chapter_seq)
    if not chapters:
        raise ValueError("no chapter text to copyedit")

    if run is None:
        run = Run(book_id=book_id, stage="copy")
    run.stage = "copy"
    run.model = "rules"
    run.mode = "local"
    run.revision = book.revision
    run.status = "running"
    run.started_at = utcnow()
    run.error = ""
    store.save_run(run)

    pending = {
        e.paragraph_id
        for status in ("proposed", "accepted")
        for e in store.list_edits(book_id=book_id, status=status)
        if e.category == "copy"
    }
    run.progress_total = len(chapters)
    store.save_run(run)
    linters = list(linters) if linters is not None else build_linters()
    used_linters: set[str] = set()
    unavailable: set[str] = set()
    saved = 0
    skipped = 0
    rejects = 0

    try:
        for seq, _title, _text in chapters:
            paragraphs = [
                p
                for p in all_paragraphs
                if p.chapter_seq == seq and p.kind == "body" and p.editable and p.text.strip()
            ]
            proposals: list[EditProposal] = []
            for paragraph in paragraphs:
                if paragraph.id in pending:
                    skipped += 1
                    continue
                for finding in scan_paragraph(paragraph.text, book.style_sheet):
                    unique = _unique(paragraph.text, finding.start, finding.end, finding.replace)
                    if unique is None:
                        continue
                    find, replace = unique
                    proposals.append(
                        EditProposal(
                            paragraph_id=paragraph.id,
                            find=find,
                            replace=replace,
                            category="copy",
                            rationale=finding.rationale,
                            confidence=finding.confidence,
                        )
                    )

            if linters:
                chapter_text, spans = _chapter_text(paragraphs)
                for linter in list(linters):
                    try:
                        findings = linter.check(chapter_text)
                    except LinterUnavailable:
                        unavailable.add(linter.name)
                        linters.remove(linter)
                        continue
                    used_linters.add(linter.name)
                    for finding in findings:
                        proposal = _map_lint(finding, spans, linter.name)
                        if proposal is not None:
                            proposals.append(proposal)
            edits, rejected = resolve_proposals(
                run_id=run.id,
                book_id=book_id,
                proposals=proposals,
                paragraphs=all_paragraphs,
                skip_paragraph_ids=pending,
            )
            store.save_edits(edits)
            saved += len(edits)
            rejects += len(rejected)
            run.progress_done += 1
            run.edit_count = saved
            run.rejected_proposals = rejects
            store.save_run(run)

        # resolve_proposals does not carry the rule name through; count rationales instead.
        by_rule: Counter = Counter()
        for edit in store.list_edits(run_id=run.id):
            by_rule[edit.rationale.split(":")[0]] += 1
        total = len(store.list_edits(run_id=run.id))
        run.edit_count = total
        run.notes = f"{total} copy edit(s)"
        if by_rule:
            run.notes += " · " + ", ".join(f"{k} {v}" for k, v in by_rule.most_common(5))
        if skipped:
            run.notes += f" · {skipped} paragraph(s) skipped (pending copy edits)"
        if rejects:
            run.notes += f" · {rejects} proposal(s) discarded"
        if used_linters:
            run.notes += f" · linters: {', '.join(sorted(used_linters))}"
        if unavailable:
            run.notes += f" · unavailable: {', '.join(sorted(unavailable))}"
        run.status = "done"
        run.finished_at = utcnow()
        store.save_run(run)
        return run
    except Exception as exc:
        run.status = "failed"
        run.error = str(exc)[:2000]
        run.finished_at = utcnow()
        store.save_run(run)
        raise
