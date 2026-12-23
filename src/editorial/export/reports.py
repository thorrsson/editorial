"""Export the editorial reports as a packet (DOCX/Markdown) or facts CSV."""

from __future__ import annotations

import csv
import io
import re
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.shared import Pt

from ..ai_tells import ai_payload
from ..bible import bible_payload
from ..continuity import continuity_payload
from ..develop import dev_payload
from ..facts import facts_payload
from ..reader_fit import reader_payload
from ..storage import Store


def collect(store: Store, book_id: str) -> dict:
    book = store.get_book(book_id)
    if book is None:
        raise KeyError(book_id)
    return {
        "book": book,
        "bible": bible_payload(store, book_id),
        "dev": dev_payload(store, book_id),
        "continuity": continuity_payload(store, book_id),
        "reader": reader_payload(store, book_id),
        "facts": facts_payload(store, book_id),
        "ai": ai_payload(store, book_id),
        "revisions": store.list_revisions(book_id),
    }


def _meta(data: dict) -> str:
    book = data["book"]
    bits = [f"Revision {book.revision}", f"{book.word_count:,} words"]
    if book.audience:
        bits.append(book.audience)
    bits.append(datetime.now().strftime("%Y-%m-%d %H:%M"))
    return " · ".join(bits)


def _md(text: str) -> str:
    return str(text or "").replace("|", "\\|").replace("\n", " ").strip()


def render_markdown(store: Store, book_id: str) -> str:
    data = collect(store, book_id)
    book = data["book"]
    out: list[str] = [
        f"# Editorial report — {book.title}",
        "",
        f"{book.author or 'Unknown author'} · {_meta(data)}",
        "",
    ]

    out += ["## Revisions", ""]
    if data["revisions"]:
        for rev in data["revisions"]:
            if rev.number == 1:
                out.append(f"- **v{rev.number}** — initial ingest, {rev.word_count:,} words")
            else:
                delta = rev.word_count - rev.words_before
                out.append(
                    f"- **v{rev.number}** — {rev.word_count:,} words ({delta:+,}); "
                    f"{rev.changed} changed, {rev.added} added, {rev.removed} removed"
                )
    else:
        out.append("_No revision records._")
    out.append("")

    out += ["## Developmental read", ""]
    dev = data["dev"]
    if dev["generation"] and dev["letter"]:
        out += [dev["letter"]["content"], ""]
        out += ["### Structural queries", ""]
        if dev["queries"]:
            for q in dev["queries"]:
                out.append(
                    f"- **[{q['severity']} · {q['status']}] {q['kind']} · "
                    f"ch.{q['chapter_seq'] or 'book'}** — {_md(q['issue'])}"
                )
                if q["suggestion"]:
                    out.append(f"  - Suggestion: {_md(q['suggestion'])}")
                if q["evidence"]:
                    out.append(f"  - Evidence: {_md(q['evidence'])}")
        else:
            out.append("_No queries._")
    else:
        out.append("_Not run yet._")
    out.append("")

    out += ["## Story bible", ""]
    bible = data["bible"]
    if bible["generation"]:
        out += [
            f"{bible['counts']['entities']} entities · {bible['counts']['claims']} claims · "
            f"{bible['counts']['contradictions']} contradiction(s)",
            "",
        ]
        if bible["disputes"]:
            out += ["### Contradictions", ""]
            for dispute in bible["disputes"]:
                out.append(
                    f"- **{_md(dispute['entity'])} · {dispute['predicate']}** — "
                    + " vs. ".join(
                        f"{_md(c['value'])} (ch.{c['chapter_seq']})" for c in dispute["claims"]
                    )
                )
            out.append("")
        out += ["### Entities", ""]
        by_entity: dict[str, list] = {}
        for claim in bible["claims"]:
            if claim["status"] == "superseded":
                continue
            by_entity.setdefault(claim["entity_id"], []).append(claim)
        for entity in bible["entities"]:
            alias = f" (aka {', '.join(entity['aliases'])})" if entity["aliases"] else ""
            out.append(f"- **{_md(entity['name'])}**{alias} — {entity['kind']}")
            for claim in by_entity.get(entity["id"], []):
                mark = " **[disputed]**" if claim["status"] == "disputed" else ""
                out.append(f"  - {claim['predicate']}: {_md(claim['value'])}{mark}")
        out.append("")
    else:
        out += ["_Not built yet._", ""]

    out += ["## Continuity", ""]
    cont = data["continuity"]
    if cont["generation"]:
        if cont["flags"]:
            for flag in cont["flags"]:
                out.append(
                    f"- **[{flag['severity']} · {flag['status']}] {_md(flag['subject'])} · "
                    f"{flag['predicate']}** — bible {_md(flag['expected'])!r}, passage "
                    f"{_md(flag['found'])!r} — “{_md(flag['quote'])}” (ch.{flag['chapter_seq']})"
                )
        else:
            out.append("_No flags._")
        out.append("")
    else:
        out += ["_Not run yet._", ""]

    out += ["## Reader fit", ""]
    reader = data["reader"]
    if reader["generation"]:
        avg = reader["averages"]
        out.append(
            f"Averages — engagement {avg['engagement']} · clarity {avg['clarity']} · "
            f"tension {avg['tension']} · impact {avg['emotional_impact']} · hook {avg['hook']}"
        )
        out.append("")
        out.append("| Chapter | Words | Engagement | Clarity | Tension | Impact | Hook |")
        out.append("|---|---|---|---|---|---|---|")
        for fit in reader["fits"]:
            out.append(
                f"| {fit['chapter_seq']}. {_md(fit['title'])} | {fit['word_count']} | "
                f"{fit['engagement']} | {fit['clarity']} | {fit['tension']} | "
                f"{fit['emotional_impact']} | {fit['hook']} |"
            )
        out.append("")
        for fit in reader["fits"]:
            out.append(f"**Chapter {fit['chapter_seq']}.** {_md(fit['summary'])}")
            for point in fit["points"]:
                label = "Would stop" if point["kind"] == "stop" else "Confused"
                out.append(f"- {label}: “{_md(point['quote'])}” — {_md(point['why'])}")
            out.append("")
    else:
        out += ["_Not run yet._", ""]

    out += ["## Fact claims", ""]
    facts = data["facts"]
    if facts["generation"]:
        c = facts["counts"]
        out += [
            f"{c['claims']} claims · {c['unsupported']} unsupported · "
            f"{c['supported']} supported · {c['disputed']} disputed "
            f"({c['unsupported_rate']:.0%} unsourced)",
            "",
            "| Status | Kind | Ch. | Claim | Quote | Source |",
            "|---|---|---|---|---|---|",
        ]
        for fact in facts["claims"]:
            out.append(
                f"| {fact['status']} | {fact['kind']} | {fact['chapter_seq']} | "
                f"{_md(fact['statement'])} | {_md(fact['quote'])} | "
                f"{_md(fact['source'] or '—')} |"
            )
        out.append("")
    else:
        out += ["_No fact ledger._", ""]

    out += ["## AI-writing signals", ""]
    ai = data["ai"]
    out += [f"> {ai['disclaimer']}", ""]
    if ai["generation"]:
        c = ai["counts"]
        out.append(
            f"{c['flagged']} of {c['examined']} paragraphs flagged ({c['rate']:.1%}) · "
            f"average score {c.get('average_score', 0)}/100 · book-level {ai.get('book_level', '?')}"
        )
        for seq, stats in (ai.get("chapters") or {}).items():
            out.append(
                f"- ch.{seq}: {stats.get('flagged', 0)}/{stats.get('examined', 0)} flagged, "
                f"average {stats.get('average', 0)}"
            )
        out.append("")
        for signal in ai["signals"]:
            out.append(
                f"- **[{signal['score']}/100] ch.{signal['chapter_seq']}** — "
                f"{', '.join(signal['categories'])} — {_md(signal['quote'])}"
            )
            if signal["matches"]:
                out.append(f"  - Matched: {_md('; '.join(signal['matches']))}")
        out.append("")
    else:
        out += ["_Not run yet._", ""]

    return "\n".join(out).strip() + "\n"


def _docx_text(doc, text: str, *, italic: bool = False) -> None:
    paragraph = doc.add_paragraph()
    run = paragraph.add_run(text)
    run.italic = italic


def render_docx(store: Store, book_id: str, out_path: str | Path) -> Path:
    data = collect(store, book_id)
    book = data["book"]
    doc = Document()
    doc.core_properties.title = f"Editorial report — {book.title}"
    doc.add_heading(f"Editorial report — {book.title}", level=0)
    _docx_text(doc, f"{book.author or 'Unknown author'} · {_meta(data)}", italic=True)

    doc.add_heading("Revisions", level=1)
    if data["revisions"]:
        for rev in data["revisions"]:
            if rev.number == 1:
                doc.add_paragraph(f"v{rev.number} — initial ingest, {rev.word_count:,} words")
            else:
                delta = rev.word_count - rev.words_before
                doc.add_paragraph(
                    f"v{rev.number} — {rev.word_count:,} words ({delta:+,}); "
                    f"{rev.changed} changed, {rev.added} added, {rev.removed} removed"
                )
    else:
        _docx_text(doc, "No revision records.", italic=True)

    doc.add_heading("Developmental read", level=1)
    dev = data["dev"]
    if dev["generation"] and dev["letter"]:
        for paragraph in dev["letter"]["content"].split("\n\n"):
            if paragraph.strip():
                _docx_text(doc, paragraph.strip())
        doc.add_heading("Structural queries", level=2)
        for q in dev["queries"] or []:
            doc.add_paragraph(
                f"[{q['severity']} · {q['status']}] {q['kind']} · "
                f"ch.{q['chapter_seq'] or 'book'} — {q['issue']}"
            )
            if q["suggestion"]:
                doc.add_paragraph(f"Suggestion: {q['suggestion']}")
            if q["evidence"]:
                doc.add_paragraph(f"Evidence: {q['evidence']}")
    else:
        _docx_text(doc, "Not run yet.", italic=True)

    doc.add_heading("Story bible", level=1)
    bible = data["bible"]
    if bible["generation"]:
        doc.add_paragraph(
            f"{bible['counts']['entities']} entities · {bible['counts']['claims']} claims · "
            f"{bible['counts']['contradictions']} contradiction(s)"
        )
        if bible["disputes"]:
            doc.add_heading("Contradictions", level=2)
            for dispute in bible["disputes"]:
                values = " vs. ".join(
                    f"{c['value']} (ch.{c['chapter_seq']})" for c in dispute["claims"]
                )
                doc.add_paragraph(f"{dispute['entity']} · {dispute['predicate']} — {values}")
        doc.add_heading("Entities", level=2)
        by_entity: dict[str, list] = {}
        for claim in bible["claims"]:
            if claim["status"] == "superseded":
                continue
            by_entity.setdefault(claim["entity_id"], []).append(claim)
        for entity in bible["entities"]:
            alias = f" (aka {', '.join(entity['aliases'])})" if entity["aliases"] else ""
            doc.add_paragraph(f"{entity['name']}{alias} — {entity['kind']}", style="Heading 3")
            for claim in by_entity.get(entity["id"], []):
                mark = " [disputed]" if claim["status"] == "disputed" else ""
                doc.add_paragraph(f"{claim['predicate']}: {claim['value']}{mark}")
    else:
        _docx_text(doc, "Not built yet.", italic=True)

    doc.add_heading("Continuity", level=1)
    cont = data["continuity"]
    if cont["generation"]:
        if cont["flags"]:
            for flag in cont["flags"]:
                doc.add_paragraph(
                    f"[{flag['severity']} · {flag['status']}] {flag['subject']} · "
                    f"{flag['predicate']}: bible {flag['expected']!r}, passage {flag['found']!r} "
                    f"— “{flag['quote']}” (ch.{flag['chapter_seq']})"
                )
        else:
            doc.add_paragraph("No flags.")
    else:
        _docx_text(doc, "Not run yet.", italic=True)

    doc.add_heading("Reader fit", level=1)
    reader = data["reader"]
    if reader["generation"]:
        avg = reader["averages"]
        doc.add_paragraph(
            f"Engagement {avg['engagement']} · clarity {avg['clarity']} · "
            f"tension {avg['tension']} · impact {avg['emotional_impact']} · hook {avg['hook']}"
        )
        table = doc.add_table(rows=1, cols=7)
        table.style = "Table Grid"
        for cell, value in zip(
            table.rows[0].cells,
            ["Chapter", "Words", "Engagement", "Clarity", "Tension", "Impact", "Hook"],
        ):
            cell.text = value
        for fit in reader["fits"]:
            row = table.add_row().cells
            row[0].text = f"{fit['chapter_seq']}. {fit['title']}"
            row[1].text = str(fit["word_count"])
            for i, key in enumerate(
                ("engagement", "clarity", "tension", "emotional_impact", "hook"), start=2
            ):
                row[i].text = str(fit[key])
        for fit in reader["fits"]:
            doc.add_paragraph(f"Chapter {fit['chapter_seq']}: {fit['summary']}")
            for point in fit["points"]:
                label = "Would stop" if point["kind"] == "stop" else "Confused"
                doc.add_paragraph(f"{label}: “{point['quote']}” — {point['why']}", style="List Bullet")
    else:
        _docx_text(doc, "Not run yet.", italic=True)

    doc.add_heading("Fact claims", level=1)
    facts = data["facts"]
    if facts["generation"]:
        c = facts["counts"]
        doc.add_paragraph(
            f"{c['claims']} claims · {c['unsupported']} unsupported · {c['supported']} supported · "
            f"{c['disputed']} disputed ({c['unsupported_rate']:.0%} unsourced)"
        )
        table = doc.add_table(rows=1, cols=5)
        table.style = "Table Grid"
        for cell, value in zip(
            table.rows[0].cells, ["Status", "Kind", "Ch.", "Claim / quote", "Source"]
        ):
            cell.text = value
        for fact in facts["claims"]:
            row = table.add_row().cells
            row[0].text = fact["status"]
            row[1].text = fact["kind"]
            row[2].text = str(fact["chapter_seq"])
            row[3].text = f"{fact['statement']}\n“{fact['quote']}”"
            row[4].text = fact["source"] or "—"
    else:
        _docx_text(doc, "No fact ledger.", italic=True)

    doc.add_heading("AI-writing signals", level=1)
    ai = data["ai"]
    _docx_text(doc, ai["disclaimer"], italic=True)
    if ai["generation"]:
        c = ai["counts"]
        doc.add_paragraph(
            f"{c['flagged']} of {c['examined']} paragraphs flagged ({c['rate']:.1%}) · "
            f"average score {c.get('average_score', 0)}/100 · book-level {ai.get('book_level', '?')}"
        )
        for seq, stats in (ai.get("chapters") or {}).items():
            doc.add_paragraph(
                f"ch.{seq}: {stats.get('flagged', 0)}/{stats.get('examined', 0)} flagged, "
                f"average {stats.get('average', 0)}"
            )
        for signal in ai["signals"]:
            doc.add_paragraph(
                f"[{signal['score']}/100] ch.{signal['chapter_seq']} — "
                f"{', '.join(signal['categories'])}"
            )
            doc.add_paragraph(f"“{signal['quote']}”")
            if signal["matches"]:
                _docx_text(doc, f"Matched: {'; '.join(signal['matches'])}", italic=True)
    else:
        _docx_text(doc, "Not run yet.", italic=True)

    out_path = Path(out_path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(out_path))
    return out_path


def render_facts_csv(store: Store, book_id: str) -> str:
    data = collect(store, book_id)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        ["id", "status", "kind", "chapter", "statement", "quote", "source", "source_url", "note"]
    )
    for fact in data["facts"]["claims"]:
        writer.writerow(
            [
                fact["id"],
                fact["status"],
                fact["kind"],
                fact["chapter_seq"],
                fact["statement"],
                fact["quote"],
                fact["source"],
                fact["source_url"],
                fact["note"],
            ]
        )
    return buffer.getvalue()


def _safe_component(value: str) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", value).strip("-")[:64] or "book"


def write_report(store: Store, book_id: str, directory: str | Path, fmt: str) -> Path:
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    safe_id = _safe_component(book_id)
    fmt = fmt.lower()
    if fmt == "docx":
        return render_docx(store, book_id, directory / f"{safe_id}-{stamp}-report.docx")
    if fmt == "md":
        path = directory / f"{safe_id}-{stamp}-report.md"
        path.write_text(render_markdown(store, book_id), encoding="utf-8")
        return path
    if fmt == "csv":
        path = directory / f"{safe_id}-{stamp}-facts.csv"
        path.write_text(render_facts_csv(store, book_id), encoding="utf-8")
        return path
    raise ValueError("format must be docx, md, or csv")
