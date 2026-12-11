"""Generate a small but awkward sample manuscript for the M0 demo.

Deliberate features:
  * heading styles (chapter detection)
  * italics inside a sentence that the stub editor will touch (formatting preservation)
  * a field code (paragraph must be marked non-editable)
  * a table (must be reported and skipped)
  * prose that the stub rules will actually fire on
"""

from pathlib import Path

from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

OUT = Path(__file__).resolve().parent.parent / "sample"
OUT.mkdir(exist_ok=True)


def build() -> Path:
    doc = Document()
    doc.core_properties.title = "The Salt Road"
    doc.core_properties.author = "Nadia Okonjo"

    doc.add_heading("Chapter One: The Crossing", level=1)

    p = doc.add_paragraph()
    p.add_run(
        "Mira had been walking since before dawn in order to reach the ferry before the tide turned. "
    )
    italic = p.add_run("She was very tired, and the wind had been at her back for hours.")
    italic.italic = True
    p.add_run(" The road smelled of wet stone and diesel. Mira had grey eyes.")

    doc.add_paragraph(
        "At this point in time she could still see the lighthouse, a white finger against the grey. "
        "She counted the flashes out of habit, though she had stopped believing that counting did any good."
    )
    doc.add_paragraph(
        "A man was standing at the end of the pier. He did not turn around. She thought, briefly, "
        "that he might be a ghost, and then she thought that was a stupid thing to think, and then "
        "she thought it again."
    )

    # A paragraph containing a field code: must be ingested but never edited.
    fielded = doc.add_paragraph()
    fielded.add_run("Ticket number: ")
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), " MERGEFIELD ticket ")
    fielded._p.append(fld)

    doc.add_heading("Chapter Two: The Ledger", level=1)
    doc.add_paragraph(
        "The office smelled of toner and cold coffee. Mira had utilize the same chair for eleven years, "
        "and due to the fact that the seat had shaped itself to her, she refused to move. "
        "Mira was thirty years old. Mira worked as a clerk."
    )
    doc.add_paragraph(
        "There were two hundred and six names in the ledger. She read them aloud, one by one, "
        "in the manner of a woman who did not trust silence."
    )

    table = doc.add_table(rows=2, cols=2)
    table.cell(0, 0).text = "Name"
    table.cell(0, 1).text = "Fare"
    table.cell(1, 0).text = "M. Adeyemi"
    table.cell(1, 1).text = "3s 6d"

    doc.add_heading("Chapter Three: The Crossing, Again", level=1)
    doc.add_paragraph(
        "She crossed in the dark, and the water was very still, and the man at the end of the pier "
        "was not there, and had never been there, and she understood that she had been talking to "
        "herself for some time. In the mirror, Mira had green eyes."
    )

    path = OUT / "the-salt-road.docx"
    doc.save(path)
    return path


def build_v2() -> Path:
    """A second draft for the revision demo: the eye colour is fixed and the
    closing chapter is expanded."""
    doc = Document(str(OUT / "the-salt-road.docx"))
    for paragraph in doc.paragraphs:
        for run in paragraph.runs:
            if "green eyes" in run.text:
                run.text = run.text.replace("green eyes", "grey eyes")
        if "talking to herself for some time" in paragraph.text:
            paragraph.add_run(
                " The ferryman knew her name, and that was worse. She walked back along the pier "
                "until the boards ran out, and then she stood at the end of them and let the "
                "cold come up through her shoes. The lighthouse kept turning. Nothing about "
                "the water had changed, which was the problem."
            )
    path = OUT / "the-salt-road-v2.docx"
    doc.save(path)
    return path


def build_nonfiction() -> Path:
    doc = Document()
    doc.core_properties.title = "The Salt Trade"
    doc.core_properties.author = "E. M. Hart"
    doc.add_heading("Chapter One: The Tollhouse", level=1)
    doc.add_paragraph(
        "The salt trade shaped the coast for three centuries. In 1742, the first tollhouse "
        "opened at Burnmouth. By 1800, more than 40,000 tons of salt passed through the "
        "harbour each year. The duty was 3 shillings per bushel."
    )
    doc.add_heading("Chapter Two: The Workers", level=1)
    doc.add_paragraph(
        "Women carried the pans on their backs, often for twelve hours a day. A pan weighed "
        "about 20 kilograms. The 1833 Factory Act did not cover salt workers. In 1845, a "
        "parliamentary report counted 1,200 workers in the parish."
    )
    path = OUT / "the-salt-trade.docx"
    doc.save(path)
    return path


def build_ai_sample() -> Path:
    doc = Document()
    doc.core_properties.title = "The Seamless Landscape"
    doc.add_heading("Chapter One: Introduction", level=1)
    doc.add_paragraph("**Introduction**")
    doc.add_paragraph(
        "In today's fast-paced world, it is important to note that the ever-evolving "
        "landscape of publishing demands that we delve into the tapestry of reader "
        "expectations and unlock the seamless potential of every manuscript. Moreover, "
        "the robust and cutting-edge frameworks of the modern era underscore the "
        "multifaceted nature of this paradigm shift."
    )
    doc.add_paragraph(
        "Mira crossed the water before dawn. The ferry was late. She counted the gulls "
        "until the counting stopped helping."
    )
    doc.add_heading("Chapter Two: Key Takeaways", level=1)
    doc.add_paragraph(
        "Ultimately, it is worth noting that a holistic approach can foster a nuanced "
        "understanding of the realm of editorial practice. Furthermore, the testament to "
        "this reality is the seamless integration of cutting-edge tools."
    )
    path = OUT / "ai-draft.docx"
    doc.save(path)
    return path


def build_style() -> Path:
    path = OUT / "style.md"
    path.write_text(
        "# House style — sample imprint\n\n"
        "- British spelling (-ise, -our, grey, realise).\n"
        "- Serial comma in lists of three or more.\n"
        "- Single quotes for dialogue, double quotes for quotes-within-dialogue.\n"
        "- Em dash closed up (word—word), ellipsis as three dots.\n"
        "- Numbers one to ninety-nine spelled out in prose.\n",
        encoding="utf-8",
    )
    return path


def build_voice() -> Path:
    path = OUT / "voice.md"
    path.write_text(
        "Mira had been walking since before dawn in order to reach the ferry before the tide turned. "
        "She was very tired, and the wind had been at her back for hours. The road smelled of wet "
        "stone and diesel.\n\n"
        "A man was standing at the end of the pier. He did not turn around. She thought, briefly, "
        "that he might be a ghost, and then she thought that was a stupid thing to think, and then "
        "she thought it again.\n",
        encoding="utf-8",
    )
    return path


if __name__ == "__main__":
    print(build())
    print(build_v2())
    print(build_nonfiction())
    print(build_ai_sample())
    print(build_style())
    print(build_voice())
