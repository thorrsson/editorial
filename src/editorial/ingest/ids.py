"""Stable, content-derived identifiers.

A paragraph's ID must survive a re-upload of the same manuscript so that
accepted edits don't evaporate. Hashing the normalized text (plus the chapter
and a duplicate counter) gives us that: unchanged text keeps its ID even if
paragraphs are inserted elsewhere in the document.
"""

from __future__ import annotations

import hashlib

HEADING_STYLES = {
    "title",
    "heading 1",
    "h1",
    "chapter",
    "chapter title",
    "part",
    "part title",
}


def normalize(text: str) -> str:
    return " ".join(text.split())


def paragraph_id(book_id: str, chapter_seq: int, text: str, occurrence: int = 0) -> str:
    """Deterministic ID for a paragraph.

    `occurrence` disambiguates repeated identical paragraphs (e.g. a repeated
    scene-break line) within the same chapter.
    """
    material = f"{book_id}|{chapter_seq}|{normalize(text)}|{occurrence}"
    digest = hashlib.blake2b(material.encode("utf-8"), digest_size=8).hexdigest()
    return f"p_{digest}"


def is_heading_style(style_name: str, outline_level: int | None) -> bool:
    if outline_level == 0:
        return True
    return style_name.strip().lower() in HEADING_STYLES
