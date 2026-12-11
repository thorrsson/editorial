from __future__ import annotations

import pytest
from docx import Document

from editorial.copyedit import copyedit_book
from editorial.ingest.service import ingest_docx
from editorial.linting import (
    LintFinding,
    LanguageToolLinter,
    LinterUnavailable,
    ValeLinter,
)


class FakeResponse:
    status_code = 200

    def json(self):
        return {
            "matches": [
                {
                    "offset": 5,
                    "length": 3,
                    "message": "Use 'is'.",
                    "replacements": [{"value": "is"}],
                    "rule": {"id": "SUBJECT_VERB"},
                }
            ]
        }


def test_languagetool_parses_replacements(monkeypatch):
    monkeypatch.setattr("editorial.linting.httpx.post", lambda *a, **k: FakeResponse())
    findings = LanguageToolLinter("http://127.0.0.1:8081").check("This are a test.")
    assert findings[0].start == 5
    assert findings[0].end == 8
    assert findings[0].replacement == "is"


def test_languagetool_refuses_a_public_host():
    with pytest.raises(ValueError):
        LanguageToolLinter("https://api.languagetool.org/v2")


def test_vale_parses_a_fake_binary(tmp_path):
    script = tmp_path / "vale"
    script.write_text(
        "#!/bin/sh\n"
        "cat <<'EOF'\n"
        '{"doc.md": [{"Span": [1, 3], "Action": {"Name": "replace", "Params": ["a"]}, '
        '"Check": "Vale.Repetition", "Message": "Repeated word"}]}\n'
        "EOF\n"
    )
    script.chmod(0o755)

    findings = ValeLinter(binary=str(script)).check("the the cat")
    assert findings[0].start == 0
    assert findings[0].end == 3
    assert findings[0].replacement == "a"


class FakeLinter:
    name = "fake"

    def check(self, text):
        start = text.index("are")
        return [
            LintFinding(
                start=start,
                end=start + 3,
                replacement="is",
                rule="FAKE",
                message="Use is.",
            )
        ]


class DeadLinter:
    name = "dead"

    def check(self, text):
        raise LinterUnavailable("not running")


def test_copy_run_merges_a_linter_finding(store, tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("This are a test sentence.")
    path = tmp_path / "lint.docx"
    doc.save(path)
    ingest_docx(store, path, book_id="lint")

    run = copyedit_book(store, "lint", linters=[FakeLinter()])
    edits = store.list_edits(run_id=run.id)
    assert any(e.replacement == "is" for e in edits)
    assert any(e.rationale.startswith("fake:") for e in edits)
    assert "linters: fake" in run.notes


def test_unavailable_linter_is_noted_not_fatal(store, tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Clean sentence.")
    path = tmp_path / "dead.docx"
    doc.save(path)
    ingest_docx(store, path, book_id="dead")

    run = copyedit_book(store, "dead", linters=[DeadLinter()])
    assert run.status == "done"
    assert "unavailable: dead" in run.notes
