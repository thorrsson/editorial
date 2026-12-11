from __future__ import annotations

import time

from editorial.ingest.service import ingest_docx
from editorial.jobs import JobWorker, enqueue, recover_jobs
from editorial.models import Run
from editorial.storage import Store


def _queued_line_job(store: Store, book_id: str = "job") -> Run:
    run = Run(book_id=book_id, stage="line_edit", status="queued", model="stub", mode="stub")
    store.save_run(run)
    enqueue(store, run, "line_edit", {"live": False, "chapter": None})
    return run


def _wait_run(store: Store, run_id: str, timeout: float = 10.0) -> Run:
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        last = store.get_run(run_id)
        if last is not None and last.status in ("done", "failed"):
            return last
        time.sleep(0.05)
    raise AssertionError(f"run did not finish: {last}")


def test_worker_executes_a_queued_job(store, sample_docx):
    ingest_docx(store, sample_docx, book_id="job")
    run = _queued_line_job(store)

    worker = JobWorker(store.path)
    worker.start()
    try:
        finished = _wait_run(store, run.id)
    finally:
        worker.stop()

    assert finished.status == "done"
    assert finished.edit_count > 0
    jobs = store.list_jobs(book_id="job")
    assert jobs[0].status == "done"


def test_running_job_is_requeued_on_recovery(store, sample_docx):
    ingest_docx(store, sample_docx, book_id="job")
    run = _queued_line_job(store)
    job = store.list_jobs(book_id="job")[0]
    job.status = "running"
    job.attempts = 1
    store.save_job(job)
    run.status = "running"
    store.save_run(run)

    assert recover_jobs(store) == 1
    assert store.get_job(job.id).status == "queued"
    assert store.get_run(run.id).status == "queued"


def test_job_is_failed_after_three_attempts(store, sample_docx):
    ingest_docx(store, sample_docx, book_id="job")
    run = _queued_line_job(store)
    job = store.list_jobs(book_id="job")[0]
    job.status = "running"
    job.attempts = 3
    store.save_job(job)
    run.status = "running"
    store.save_run(run)

    assert recover_jobs(store) == 0
    assert store.get_job(job.id).status == "failed"
    assert store.get_run(run.id).status == "failed"


def test_api_run_creates_a_job(client, sample_docx):
    import os

    with open(sample_docx, "rb") as f:
        client.post(
            "/api/books",
            files={
                "file": (
                    "book.docx",
                    f,
                    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                )
            },
            data={"book_id": "job"},
        )
    r = client.post("/api/books/job/runs", json={"live": False})
    assert r.status_code == 200
    store = Store(os.environ["EDITORIAL_DB"])
    jobs = store.list_jobs(book_id="job")
    assert jobs and jobs[0].run_id == r.json()["run"]["id"]
