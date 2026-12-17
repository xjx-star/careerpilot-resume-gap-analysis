import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from careerpilot.extractor import extract_job_requirements
from careerpilot.gap_analyzer import analyze_resume_gap
from careerpilot.llm_client import MockModelClient
from careerpilot.storage import SQLiteRepository


def add_job(repo: SQLiteRepository) -> dict:
    return repo.add_document(
        kind="job_description",
        source_name="job.txt",
        mime_type="text/plain",
        size_bytes=6,
        content="Python",
    )


def test_file_history_survives_repository_restart(tmp_path: Path) -> None:
    path = tmp_path / "persist.db"
    original = SQLiteRepository(path)
    original.initialize()
    document = add_job(original)
    report = original.add_report(
        job_document_id=document["id"],
        analysis=extract_job_requirements("Python", MockModelClient()),
        mode="mock",
    )
    original.close()
    restarted = SQLiteRepository(path)
    restarted.initialize()
    assert restarted.get_document(document["id"])["content"] == "Python"
    assert restarted.get_report(report["id"])["mode"] == "mock"
    assert restarted.get_report(report["id"])["analysis"]["requirements"]
    restarted.close()


def test_memory_repository_handles_worker_threads() -> None:
    repo = SQLiteRepository(":memory:")
    repo.initialize()
    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            saved = list(pool.map(lambda _: add_job(repo), range(12)))
        assert len(repo.list_documents()) == 12
        assert len({row["id"] for row in saved}) == 12
    finally:
        repo.close()


def test_foreign_key_failure_rolls_back_without_breaking_repository(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "foreign-key.db")
    repo.initialize()
    analysis = extract_job_requirements("Python", MockModelClient())
    with pytest.raises(sqlite3.IntegrityError):
        repo.add_report(job_document_id="missing", analysis=analysis)
    assert repo.list_reports() == []
    assert add_job(repo)["id"]


def test_task_stage_results_are_idempotent(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "idempotent.db")
    repo.initialize()
    job = add_job(repo)
    resume = repo.add_document(
        kind="resume",
        source_name="resume.txt",
        mime_type="text/plain",
        size_bytes=20,
        content="项目使用 Python。",
    )
    requirements = extract_job_requirements("Python", MockModelClient())
    task_id = "task-for-idempotency"

    first_report = repo.add_report(
        job_document_id=job["id"],
        analysis=requirements,
        mode="mock",
        task_id=task_id,
    )
    second_report = repo.add_report(
        job_document_id=job["id"],
        analysis=requirements,
        mode="mock",
        task_id=task_id,
    )
    assert second_report["id"] == first_report["id"]
    assert repo.get_report_for_task(task_id)["id"] == first_report["id"]

    gap = analyze_resume_gap("项目使用 Python。", requirements, MockModelClient())
    first_gap = repo.add_gap_report(
        job_report_id=first_report["id"],
        resume_document_id=resume["id"],
        analysis=gap,
        mode="mock",
        task_id=task_id,
    )
    second_gap = repo.add_gap_report(
        job_report_id=first_report["id"],
        resume_document_id=resume["id"],
        analysis=gap,
        mode="mock",
        task_id=task_id,
    )
    assert second_gap["id"] == first_gap["id"]
    assert repo.get_gap_report_for_task(task_id)["id"] == first_gap["id"]
    repo.close()


def test_existing_reports_migrate_without_data_loss(tmp_path: Path) -> None:
    path = tmp_path / "legacy.db"
    connection = sqlite3.connect(path)
    try:
        connection.executescript("""
            CREATE TABLE documents (id TEXT PRIMARY KEY, kind TEXT, source_name TEXT, mime_type TEXT,
                size_bytes INTEGER, char_count INTEGER, content TEXT, created_at TEXT);
            CREATE TABLE reports (id TEXT PRIMARY KEY, job_document_id TEXT, role_title TEXT,
                summary TEXT, requirement_count INTEGER, analysis_json TEXT, created_at TEXT);
            INSERT INTO documents VALUES ('old-doc','job_description','old.txt','text/plain',6,6,
                'Python','2026-09-19T00:00:00Z');
        """)
        payload = extract_job_requirements("Python", MockModelClient()).model_dump()
        connection.execute(
            "INSERT INTO reports VALUES (?,?,?,?,?,?,?)",
            (
                "old-report",
                "old-doc",
                "old title",
                "old summary",
                1,
                json.dumps(payload),
                "2026-09-19T00:00:00Z",
            ),
        )
        connection.commit()
    finally:
        connection.close()
    repo = SQLiteRepository(path)
    repo.initialize()
    repo.initialize()  # Repeated startup must keep the same schema and records.
    saved = repo.get_report("old-report")
    assert saved["analysis"] == payload
    assert saved["mode"] == "unknown"
    assert saved["model_name"] is None
    assert repo.get_document("old-doc")["content"] == "Python"


def test_deep_delete_blocks_when_input_task_is_queued(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "cleanup.db")
    repo.initialize()
    job = add_job(repo)
    resume_text = "项目使用 Python。"
    resume = repo.add_document(
        kind="resume",
        source_name="resume.txt",
        mime_type="text/plain",
        size_bytes=20,
        content=resume_text,
    )
    requirements = extract_job_requirements("Python", MockModelClient())
    report = repo.add_report(job_document_id=job["id"], analysis=requirements, mode="mock")
    gap = analyze_resume_gap(resume_text, requirements, MockModelClient())
    saved_gap = repo.add_gap_report(
        job_report_id=report["id"],
        resume_document_id=resume["id"],
        analysis=gap,
        mode="mock",
    )
    repo.create_task(
        job_document_id=job["id"],
        resume_document_id=resume["id"],
        mode="mock",
    )

    with pytest.raises(ValueError, match="queued or running"):
        repo.delete_gap_report_and_sources(saved_gap["id"])
    assert repo.get_gap_report(saved_gap["id"]) is not None
    repo.close()


def test_gap_report_delete_protects_task_history_references(tmp_path: Path) -> None:
    repo = SQLiteRepository(tmp_path / "report-reference.db")
    repo.initialize()
    job = add_job(repo)
    resume = repo.add_document(
        kind="resume",
        source_name="resume.txt",
        mime_type="text/plain",
        size_bytes=20,
        content="项目使用 Python。",
    )
    requirements = extract_job_requirements("Python", MockModelClient())
    report = repo.add_report(job_document_id=job["id"], analysis=requirements, mode="mock")
    gap = analyze_resume_gap("项目使用 Python。", requirements, MockModelClient())
    saved_gap = repo.add_gap_report(
        job_report_id=report["id"],
        resume_document_id=resume["id"],
        analysis=gap,
        mode="mock",
    )
    task = repo.create_task(
        job_document_id=job["id"],
        resume_document_id=resume["id"],
        mode="mock",
    )
    repo.update_task(
        task["id"],
        status="succeeded",
        current_step="complete",
        result_gap_report_id=saved_gap["id"],
    )

    with pytest.raises(ValueError, match="task history"):
        repo.delete_gap_report(saved_gap["id"])
    with pytest.raises(ValueError, match="task history"):
        repo.delete_gap_report_and_sources(saved_gap["id"])
    assert repo.get_gap_report(saved_gap["id"]) is not None
    repo.close()
