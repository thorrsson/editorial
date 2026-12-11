"""Revision-aware text extraction and accept/reject helpers.

Used to verify the tracked-changes export without needing Word: simulate
"accept all" and compare against the expected edited text.
"""

from __future__ import annotations

from pathlib import Path

from docx import Document
from docx.oxml.ns import qn

from ..ingest.docx_reader import run_text


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _text_of_run(run_el) -> str:
    parts: list[str] = []
    for child in run_el:
        name = _local(child.tag)
        if name in ("t", "delText"):
            parts.append(child.text or "")
        elif name == "tab":
            parts.append("\t")
        elif name in ("br", "cr"):
            parts.append("\n")
    return "".join(parts)


def paragraph_visible_text(p_el, mode: str = "accept") -> str:
    """Text as Word would show it after accepting (`accept`) or rejecting (`reject`)."""
    parts: list[str] = []
    for child in p_el:
        name = _local(child.tag)
        if name == "r":
            parts.append(_text_of_run(child))
        elif name == "ins" and mode == "accept":
            parts.extend(_text_of_run(r) for r in child.findall(qn("w:r")))
        elif name == "del" and mode == "reject":
            parts.extend(_text_of_run(r) for r in child.findall(qn("w:r")))
    return "".join(parts)


def visible_paragraphs(path: str | Path, mode: str = "accept") -> list[str]:
    doc = Document(str(path))
    return [paragraph_visible_text(p._p, mode) for p in doc.paragraphs]


def resolve_all_revisions(src: str | Path, out: str | Path, accept: bool = True) -> None:
    """Write a clean copy with all revisions accepted (or all rejected)."""
    doc = Document(str(src))
    body = doc.element.body

    drops = "w:ins" if not accept else "w:del"
    unwrap = "w:del" if not accept else "w:ins"

    for el in list(body.iter(qn(drops))):
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)

    for el in list(body.iter(qn(unwrap))):
        parent = el.getparent()
        if parent is None:
            continue
        idx = parent.index(el)
        for child in list(el):
            parent.insert(idx, child)
            idx += 1
        parent.remove(el)

    doc.save(str(out))
