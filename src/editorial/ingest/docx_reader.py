"""DOCX reading.

Scope for M0: top-level body paragraphs. Tables, text boxes, headers/footers,
footnotes and fields are detected and reported, never silently edited.

The reader is intentionally strict: a paragraph is `editable` only if it
contains nothing but text runs. Everything else is still ingested (so chapter
structure and anchors stay intact) but is excluded from agent input and export.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

from .ids import HEADING_STYLES, is_heading_style

SCENE_BREAK_RE = re.compile(r"^\s*(?:\*{3,}|-{3,}|~{3,}|#{3,}|(?:\*\s*){3,})\s*$")

CHAPTER_FALLBACK_RE = re.compile(
    r"^(chapter|part|book|prologue|epilogue|introduction|conclusion)\b",
    re.IGNORECASE,
)

# Children of a run we can reproduce losslessly as text.
RUN_TEXT_CHILDREN = {"t", "tab", "br", "cr", "lastRenderedPageBreak", "noBreakHyphen", "softHyphen"}
RUN_OK_CHILDREN = RUN_TEXT_CHILDREN | {"rPr"}

@dataclass
class ParsedParagraph:
    docx_index: int
    text: str
    style: str
    kind: str  # body | heading
    editable: bool
    block_reason: str = ""
    chapter_seq: int = 0
    chapter_title: str = ""
    seq: int = 0
    scene_seq: int = 0


@dataclass
class ParsedBook:
    title: str
    paragraphs: list[ParsedParagraph] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    chapter_detection: str = "headings"

    @property
    def word_count(self) -> int:
        return sum(len(p.text.split()) for p in self.paragraphs)


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _outline_level(p_el) -> int | None:
    ppr = p_el.find(qn("w:pPr"))
    if ppr is None:
        return None
    lvl = ppr.find(qn("w:outlineLvl"))
    if lvl is None:
        return None
    try:
        return int(lvl.get(qn("w:val")) or -1)
    except ValueError:
        return None


def run_text(run_el) -> tuple[str, list[str]]:
    """Text contributed by a run, plus any unsupported child tags found."""
    parts: list[str] = []
    problems: list[str] = []
    for rc in run_el:
        rname = _local(rc.tag)
        if rname not in RUN_OK_CHILDREN:
            problems.append(rname)
            continue
        if rname == "t":
            parts.append(rc.text or "")
        elif rname == "tab":
            parts.append("\t")
        elif rname in ("br", "cr"):
            parts.append("\n")
    return "".join(parts), problems


def read_paragraph_element(p_el) -> tuple[str, bool, str]:
    """Return (text, editable, reason) for a `w:p` element."""
    parts: list[str] = []
    problems: list[str] = []

    for child in p_el:
        name = _local(child.tag)
        if name == "pPr":
            continue
        if name == "r":
            text, run_problems = run_text(child)
            parts.append(text)
            problems.extend(f"run contains <{p}>" for p in run_problems)
            continue
        if name in ("bookmarkStart", "bookmarkEnd", "proofErr"):
            continue
        problems.append(f"paragraph contains <{name}>")

    text = "".join(parts)
    if problems:
        return text, False, "; ".join(sorted(set(problems)))
    return text, True, ""


# Backwards-compatible private alias (used by tests / older call sites).
_read_paragraph = read_paragraph_element


def read_docx(path: str | Path) -> ParsedBook:
    doc = Document(str(path))
    title = Path(path).stem

    raw: list[ParsedParagraph] = []
    for idx, para in enumerate(doc.paragraphs):
        text, editable, reason = _read_paragraph(para._p)
        style_name = para.style.name if para.style is not None else ""
        lvl = _outline_level(para._p)
        heading = is_heading_style(style_name, lvl)
        raw.append(
            ParsedParagraph(
                docx_index=idx,
                text=text,
                style=style_name,
                kind="heading" if heading else "body",
                editable=editable and not heading,
                block_reason=reason,
            )
        )

    book = ParsedBook(title=title, paragraphs=raw)

    has_revisions = any(
        not p.editable and "contains <ins>" in p.block_reason
        or not p.editable and "contains <del>" in p.block_reason
        for p in raw
    )
    if has_revisions:
        book.warnings.append(
            "Document already contains tracked changes. Those paragraphs were excluded; "
            "run against a clean base revision (or pass --allow-revisions)."
        )

    if doc.tables:
        book.warnings.append(
            f"{len(doc.tables)} table(s) were skipped — M0 edits body paragraphs only."
        )
    if doc.inline_shapes:
        book.warnings.append(
            f"{len(doc.inline_shapes)} inline image(s) were skipped (never modified)."
        )

    # chapter detection: explicit heading styles, else a conservative fallback
    structured = [p for p in raw if p.kind == "heading"]
    if not structured:
        for p in raw:
            stripped = p.text.strip()
            if not stripped or len(stripped) > 80:
                continue
            caps = (
                len(stripped) > 3
                and stripped.upper() == stripped
                and any(ch.isalpha() for ch in stripped)
                and not stripped.endswith(".")
            )
            if CHAPTER_FALLBACK_RE.match(stripped) or caps:
                p.kind = "heading"
                p.editable = False
                p.block_reason = "detected as heading (no heading styles in document)"
                structured.append(p)
        if structured:
            book.chapter_detection = "fallback-heuristic"
            book.warnings.append(
                f"No Word heading styles found; detected {len(structured)} chapter heading(s) "
                "heuristically. Confirm chapter splits before running edits."
            )
        else:
            book.chapter_detection = "single-chapter"
            book.warnings.append("No chapter structure detected; treating the book as one chapter.")

    # assign chapters, sequence numbers, and scenes
    chapter_seq = 0
    chapter_title = "(front matter)"
    seq = 0
    scene = 0
    for p in raw:
        if p.kind == "heading":
            chapter_seq += 1
            chapter_title = p.text.strip() or f"Chapter {chapter_seq}"
            p.chapter_seq = chapter_seq
            p.chapter_title = chapter_title
            p.seq = 0
            p.scene_seq = 0
            seq = 0
            scene = 0
            continue
        if p.kind == "body" and SCENE_BREAK_RE.match(p.text.strip()):
            p.chapter_seq = chapter_seq
            p.chapter_title = chapter_title
            p.scene_seq = scene
            p.editable = False
            p.block_reason = "scene break"
            scene += 1
            continue
        if chapter_seq == 0:
            chapter_title = "(front matter)"
        p.chapter_seq = chapter_seq
        p.chapter_title = chapter_title
        p.seq = seq
        p.scene_seq = scene
        seq += 1

    if not any(p.kind == "heading" for p in raw):
        for p in raw:
            p.chapter_seq = 0
            p.chapter_title = "(front matter)"

    book.title = doc.core_properties.title or title
    return book


def heading_styles_available() -> set[str]:
    return set(HEADING_STYLES)
