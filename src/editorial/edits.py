"""Resolving agent proposals into addressable, non-overlapping edits.

Agents quote text, we locate it. A proposal that doesn't match exactly once is
rejected rather than guessed at — a silently misplaced edit is worse than a
missing one.
"""

from __future__ import annotations

import difflib
from collections import defaultdict

from .models import Edit, EditProposal, Paragraph, Rejection


def occurrences(haystack: str, needle: str) -> list[int]:
    out, start = [], 0
    while True:
        i = haystack.find(needle, start)
        if i < 0:
            return out
        out.append(i)
        start = i + 1


def resolve_proposals(
    *,
    run_id: str,
    book_id: str,
    proposals: list[EditProposal],
    paragraphs: list[Paragraph],
    skip_paragraph_ids: set[str] | None = None,
) -> tuple[list[Edit], list[Rejection]]:
    """Turn proposals into Edit records with verified spans.

    Rules:
      * target must exist, be active, and be editable
      * `find` must occur exactly once in the paragraph
      * no-op edits are dropped
      * within a paragraph, overlapping edits are rejected (first by position wins)
    """
    by_id = {p.id: p for p in paragraphs}
    skip = skip_paragraph_ids or set()

    resolved: list[Edit] = []
    rejected: list[Rejection] = []

    for prop in proposals:
        para = by_id.get(prop.paragraph_id)
        if para is None:
            rejected.append(
                Rejection(
                    paragraph_id=prop.paragraph_id,
                    find=prop.find,
                    reason="unknown paragraph_id",
                )
            )
            continue
        if prop.paragraph_id in skip:
            rejected.append(
                Rejection(paragraph_id=prop.paragraph_id, find=prop.find, reason="paragraph already pending review")
            )
            continue
        if not para.editable:
            rejected.append(
                Rejection(
                    paragraph_id=prop.paragraph_id,
                    find=prop.find,
                    reason=f"paragraph is not editable: {para.edit_block_reason or 'structured content'}",
                )
            )
            continue
        if prop.replace == prop.find:
            rejected.append(Rejection(paragraph_id=prop.paragraph_id, find=prop.find, reason="no-op edit"))
            continue
        hits = occurrences(para.text, prop.find)
        if not hits:
            rejected.append(
                Rejection(
                    paragraph_id=prop.paragraph_id,
                    find=prop.find[:120],
                    reason="quoted text not found in paragraph",
                )
            )
            continue
        if len(hits) > 1:
            rejected.append(
                Rejection(
                    paragraph_id=prop.paragraph_id,
                    find=prop.find[:120],
                    reason=f"ambiguous: quoted text occurs {len(hits)} times",
                )
            )
            continue

        start = hits[0]
        resolved.append(
            Edit(
                run_id=run_id,
                book_id=book_id,
                paragraph_id=prop.paragraph_id,
                char_start=start,
                char_end=start + len(prop.find),
                original=prop.find,
                replacement=prop.replace,
                category=prop.category,
                rationale=prop.rationale,
                confidence=prop.confidence,
            )
        )

    return _drop_overlaps(resolved, rejected, by_id)


def _drop_overlaps(
    edits: list[Edit], rejected: list[Rejection], by_id: dict[str, Paragraph]
) -> tuple[list[Edit], list[Rejection]]:
    grouped: dict[str, list[Edit]] = defaultdict(list)
    for e in edits:
        grouped[e.paragraph_id].append(e)

    kept: list[Edit] = []
    for para_id, group in grouped.items():
        group.sort(key=lambda e: (e.char_start, -(e.char_end - e.char_start)))
        last_end = -1
        for e in group:
            if e.char_start < last_end:
                rejected.append(
                    Rejection(
                        paragraph_id=para_id,
                        find=e.original[:120],
                        reason="overlaps an earlier edit for the same text",
                    )
                )
                continue
            kept.append(e)
            last_end = e.char_end

    kept.sort(key=lambda e: (by_id[e.paragraph_id].docx_index, e.char_start))
    return kept, rejected


def apply_edits(text: str, edits: list[Edit]) -> str:
    """Apply non-overlapping edits to a string (used for preview/verification)."""
    out, cursor = [], 0
    for e in sorted(edits, key=lambda e: e.char_start):
        if e.char_start < cursor:
            raise ValueError("overlapping edits")
        out.append(text[cursor : e.char_start])
        out.append(e.replacement)
        cursor = e.char_end
    out.append(text[cursor:])
    return "".join(out)


def _match_score(a: str, b: str) -> float:
    """Similarity that tolerates an added sentence but not a rewrite.

    Plain SequenceMatcher ratio penalizes length growth too harshly: appending
    one sentence to a paragraph halves it. Containment (matched / shorter
    length) is too generous on its own, so take the better of the two with a
    small penalty on containment.
    """
    sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
    matched = sum(block.size for block in sm.get_matching_blocks())
    total = len(a) + len(b)
    ratio = (2 * matched / total) if total else 1.0
    shortest = min(len(a), len(b))
    containment = (matched / shortest) if shortest else 1.0
    return max(ratio, 0.95 * containment)


def reanchor(
    *,
    original_text: str,
    original: str,
    replacement: str,
    candidates: list[Paragraph],
    threshold: float = 0.85,
) -> tuple[Paragraph, int] | None:
    """Find the paragraph in a revised manuscript that best matches an old one.

    Returns (paragraph, char_start) when there is one clear match above
    `threshold` whose quoted text still occurs exactly once.
    """
    if not candidates:
        return None
    scored = sorted(
        ((_match_score(original_text, c.text), c) for c in candidates),
        key=lambda t: t[0],
        reverse=True,
    )
    best_score, best = scored[0]
    if best_score < threshold:
        return None
    if len(scored) > 1 and best_score - scored[1][0] < 0.02 and scored[1][1].id != best.id:
        return None  # ambiguous match; don't guess
    if best.text.count(original) != 1:
        return None
    return best, best.text.index(original)
