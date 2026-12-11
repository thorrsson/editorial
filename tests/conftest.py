import time

import pytest
from docx import Document
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from fastapi.testclient import TestClient

from editorial.agents.llm import ChatResult
from editorial.storage import Store

ENV_KEYS = [
    "EDITORIAL_BASE_URL",
    "OPENAI_BASE_URL",
    "EDITORIAL_MODEL",
    "OPENAI_MODEL",
    "EDITORIAL_API_KEY",
    "OPENAI_API_KEY",
]


class FakeClient:
    default_model = "fake-1"

    def chat(self, **kw) -> ChatResult:
        return ChatResult(text="OK", tokens_in=3, tokens_out=1)


@pytest.fixture
def client(tmp_path, monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("EDITORIAL_CONFIG_DIR", str(tmp_path / "cfg"))
    monkeypatch.setenv("EDITORIAL_DB", str(tmp_path / "api.db"))
    monkeypatch.setenv("EDITORIAL_UPLOADS", str(tmp_path / "uploads"))
    monkeypatch.setenv("EDITORIAL_EXPORTS", str(tmp_path / "exports"))
    monkeypatch.setattr("editorial.api.app.config.build_client", lambda *a, **k: FakeClient())

    from editorial.api.app import app

    with TestClient(app) as c:
        yield c


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path / "test.db")


@pytest.fixture
def sample_docx(tmp_path):
    doc = Document()
    doc.core_properties.title = "Test Book"
    doc.add_heading("Chapter One", level=1)
    doc.add_paragraph("Mira was very tired in order to get home.")
    p = doc.add_paragraph()
    p.add_run("She walked. ")
    r = p.add_run("The road was very long.")
    r.italic = True
    doc.add_heading("Chapter Two", level=1)
    doc.add_paragraph("At this point in time, she had utilize the map.")
    path = tmp_path / "book.docx"
    doc.save(path)
    return path


@pytest.fixture
def docx_with_field(tmp_path):
    doc = Document()
    doc.add_heading("Chapter One", level=1)
    p = doc.add_paragraph()
    p.add_run("Ticket number: ")
    fld = OxmlElement("w:fldSimple")
    fld.set(qn("w:instr"), " MERGEFIELD ticket ")
    p._p.append(fld)
    doc.add_paragraph("This paragraph is plain and editable.")
    path = tmp_path / "field.docx"
    doc.save(path)
    return path


@pytest.fixture
def wait_for_run():
    """Poll an async run until it finishes (the API no longer blocks)."""

    def _wait(client, run_id: str, timeout: float = 10.0):
        deadline = time.time() + timeout
        last = None
        while time.time() < deadline:
            last = client.get(f"/api/runs/{run_id}").json()
            if last["run"]["status"] in ("done", "failed"):
                return last
            time.sleep(0.02)
        raise AssertionError(f"run {run_id} did not finish in {timeout}s: {last}")

    return _wait
