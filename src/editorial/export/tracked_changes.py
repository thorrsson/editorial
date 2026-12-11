"""Emit accepted edits as genuine Word tracked changes.

`python-docx` cannot write revisions, so this module manipulates the
`w:ins` / `w:del` elements directly. Formatting is preserved per character:
each output run inherits the `w:rPr` of the run it replaces, so italics and
bold inside an edited sentence survive.

Safety rule: an edit is only applied if the paragraph text at `docx_index`
still matches the text the edit was resolved against. Otherwise the export
aborts — a mis-anchored tracked change is worse than a failed export.
"""

from __future__ import annotations

import copy
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from ..ingest.docx_reader import read_paragraph_element, run_text
from ..models import Edit, Paragraph

_counter = 1000


def _next_id() -> int:
    global _counter
    _counter += 1
    return _counter


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def _iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class AnchorMismatch(RuntimeError):
    def __init__(self, paragraph_id: str, docx_index: int, expected: str, found: str):
        self.paragraph_id = paragraph_id
        self.docx_index = docx_index
        self.expected = expected
        self.found = found
        super().__init__(
            f"paragraph {paragraph_id} at docx index {docx_index} no longer matches the "
            f"text this edit was resolved against (expected {len(expected)} chars, "
            f"found {len(found)}). Re-ingest before exporting."
        )


@dataclass
class ExportReport:
    output_path: str
    paragraphs_changed: int = 0
    edits_applied: int = 0
    warnings: list[str] = field(default_factory=list)


def _char_styles(p_el) -> list[tuple[int, int, object | None]]:
    """(start, end, rPr) per run, in character offsets of the paragraph."""
    styles: list[tuple[int, int, object | None]] = []
    pos = 0
    for run in p_el.findall(qn("w:r")):
        text, _ = run_text(run)
        styles.append((pos, pos + len(text), run.find(qn("w:rPr"))))
        pos += len(text)
    return styles


def _style_at(styles: list[tuple[int, int, object | None]], offset: int, total: int):
    if not styles:
        return None
    for start, end, rpr in styles:
        if start <= offset < end:
            return rpr
    return styles[-1][2]


def _append_run(p_el, text: str, rpr, kind: str, author: str, when: str) -> None:
    if not text:
        return
    run = OxmlElement("w:r")
    if rpr is not None:
        run.append(copy.deepcopy(rpr))
    t = OxmlElement("w:delText" if kind == "del" else "w:t")
    t.set(qn("xml:space"), "preserve")
    t.text = text
    run.append(t)

    if kind == "keep":
        p_el.append(run)
        return

    wrapper = OxmlElement("w:ins" if kind == "ins" else "w:del")
    wrapper.set(qn("w:id"), str(_next_id()))
    wrapper.set(qn("w:author"), author)
    wrapper.set(qn("w:date"), when)
    wrapper.append(run)
    p_el.append(wrapper)


def rebuild_paragraph(p_el, full_text: str, edits: list[Edit], author: str, when: str) -> None:
    edits = sorted(edits, key=lambda e: e.char_start)
    styles = _char_styles(p_el)

    def style_at(offset: int):
        return _style_at(styles, offset, len(full_text))

    # Remove content, keep paragraph properties and bookmark markers.
    for child in list(p_el):
        if _local(child.tag) in ("pPr", "bookmarkStart", "bookmarkEnd"):
            continue
        p_el.remove(child)

    segments: list[tuple[str, str, int, int]] = []  # kind, text, start, end
    cursor = 0
    for e in edits:
        if e.char_start > cursor:
            segments.append(("keep", full_text[cursor : e.char_start], cursor, e.char_start))
        segments.append(("del", full_text[e.char_start : e.char_end], e.char_start, e.char_end))
        if e.replacement:
            segments.append(("ins", e.replacement, e.char_start, e.char_start))
        cursor = e.char_end
    if cursor < len(full_text):
        segments.append(("keep", full_text[cursor:], cursor, len(full_text)))

    for kind, text, start, end in segments:
        if kind == "ins":
            _append_run(p_el, text, style_at(start), "ins", author, when)
            continue
        i = start
        while i < end:
            rpr = style_at(i)
            j = i + 1
            while j < end and style_at(j) is rpr:
                j += 1
            _append_run(p_el, full_text[i:j], rpr, kind, author, when)
            i = j


def export_tracked_changes(
    *,
    source_path: str | Path,
    out_path: str | Path,
    paragraphs: list[Paragraph],
    edits: list[Edit],
    author: str = "Editorial Fleet",
    when: str | None = None,
) -> ExportReport:
    accepted = [e for e in edits if e.status == "accepted"]
    report = ExportReport(output_path=str(out_path))
    if not accepted:
        report.warnings.append("No accepted edits; nothing to export.")
        return report

    by_id = {p.id: p for p in paragraphs}
    grouped: dict[str, list[Edit]] = defaultdict(list)
    for e in accepted:
        grouped[e.paragraph_id].append(e)

    doc = Document(str(source_path))
    doc_paras = doc.paragraphs
    when = when or _iso_now()

    for para_id, group in sorted(
        grouped.items(), key=lambda kv: by_id[kv[0]].docx_index if kv[0] in by_id else 10**9
    ):
        para = by_id.get(para_id)
        if para is None:
            report.warnings.append(f"{para_id}: paragraph no longer exists; skipped.")
            continue
        if para.docx_index >= len(doc_paras):
            raise AnchorMismatch(para_id, para.docx_index, para.text, "<missing>")

        p_el = doc_paras[para.docx_index]._p
        current, editable, reason = read_paragraph_element(p_el)
        if not editable:
            report.warnings.append(f"{para_id}: no longer editable ({reason}); skipped.")
            continue
        if current != para.text:
            raise AnchorMismatch(para_id, para.docx_index, para.text, current)

        valid = [e for e in group if 0 <= e.char_start < e.char_end <= len(current)]
        if len(valid) != len(group):
            report.warnings.append(f"{para_id}: {len(group) - len(valid)} out-of-range edit(s) skipped.")
        if not valid:
            continue
        for e in valid:
            if current[e.char_start : e.char_end] != e.original:
                raise AnchorMismatch(para_id, para.docx_index, e.original, current[e.char_start : e.char_end])

        rebuild_paragraph(p_el, current, valid, author, when)
        report.paragraphs_changed += 1
        report.edits_applied += len(valid)

    doc.save(str(out_path))
    return report
