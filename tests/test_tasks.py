import time
from pathlib import Path

from fastapi.testclient import TestClient

from careerpilot.app import create_app
from careerpilot.storage import SQLiteRepository

ROOT = Path(__file__).resolve().parents[1]


def make_client(tmp_path: Path) -> TestClient:
    repository = SQLiteRepository(tmp_path / "task-test.sqlite3")
    env_file = tmp_path / "no-secrets.env"
    env_file.write_text("ALLOW_LIVE_MODE=true\n", encoding="utf-8")
    return TestClient(create_app(repository, env_file=env_file))


def upload(client: TestClient, filename: str, kind: str) -> dict:
    content = (ROOT / "data" / "samples" / filename).read_bytes()
    response = client.post(
        "/documents",
        data={"kind": kind},
        files={"file": (filename, content, "text/markdown")},
    )
    assert response.status_code == 201
    return response.json()


def wait_for_task(client: TestClient, task_id: str) -> dict:
    for _ in range(50):
        task = client.get(f"/tasks/{task_id}").json()
        if task["status"] in {"succeeded", "failed", "cancelled"}:
            return task
        time.sleep(0.02)
    raise AssertionError("task did not finish in time")


def test_background_task_persists_checkpoints_and_events(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        job = upload(client, "jd_backend_sample.md", "job_description")
        resume = upload(client, "resume_sample.md", "resume")
        response = client.post(
            "/tasks",
            json={
                "job_document_id": job["id"],
                "resume_document_id": resume["id"],
                "mode": "mock",
            },
        )
        assert response.status_code == 202
        task_id = response.json()["id"]

        task = wait_for_task(client, task_id)
        assert task["status"] == "succeeded"
        assert task["current_step"] == "complete"
        assert task["result_gap_report_id"]
        assert task["checkpoint"]["job_report_id"]
        assert task["checkpoint"]["gap_report_id"] == task["result_gap_report_id"]

        events = client.get(f"/tasks/{task_id}/events")
        assert events.status_code == 200
        event_types = [event["event_type"] for event in events.json()]
        assert event_types[0] == "task_queued"
        assert "step_checkpointed" in event_types
        assert event_types[-1] == "task_succeeded"
        incremental = client.get(f"/tasks/{task_id}/events?after_sequence=1")
        assert incremental.status_code == 200
        assert all(event["sequence"] > 1 for event in incremental.json())


def test_task_rejects_wrong_document_kinds(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        job = upload(client, "jd_backend_sample.md", "job_description")
        response = client.post(
            "/tasks",
            json={
                "job_document_id": job["id"],
                "resume_document_id": job["id"],
                "mode": "mock",
            },
        )
        assert response.status_code == 422


def test_active_tasks_can_be_listed_for_browser_recovery(tmp_path: Path) -> None:
    repository = SQLiteRepository(tmp_path / "active-tasks.sqlite3")
    with TestClient(create_app(repository, env_file=tmp_path / "no-secrets.env")) as client:
        job = upload(client, "jd_backend_sample.md", "job_description")
        resume = upload(client, "resume_sample.md", "resume")
        task = repository.create_task(
            job_document_id=job["id"],
            resume_document_id=resume["id"],
            mode="mock",
        )

        response = client.get("/tasks?active_only=true")
        assert response.status_code == 200
        assert [item["id"] for item in response.json()] == [task["id"]]


def test_failed_task_can_be_retried_from_its_checkpoint(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        job = upload(client, "jd_backend_sample.md", "job_description")
        resume = upload(client, "resume_sample.md", "resume")
        created = client.post(
            "/tasks",
            json={
                "job_document_id": job["id"],
                "resume_document_id": resume["id"],
                "mode": "live",
            },
        )
        assert created.status_code == 202
        task_id = created.json()["id"]
        failed = wait_for_task(client, task_id)
        assert failed["status"] == "failed"
        assert "MODEL_API_KEY" in failed["error_message"]

        retried = client.post(f"/tasks/{task_id}/retry")
        assert retried.status_code == 202
        assert retried.json()["status"] in {"queued", "running", "failed"}
        events = client.get(f"/tasks/{task_id}/events").json()
        assert any(event["event_type"] == "task_requeued" for event in events)


def test_task_can_start_from_user_confirmed_job_report(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        job = upload(client, "jd_backend_sample.md", "job_description")
        resume = upload(client, "resume_sample.md", "resume")
        extraction = client.post(
            "/reports", json={"job_document_id": job["id"], "mode": "mock"}
        )
        assert extraction.status_code == 201
        task_response = client.post(
            "/tasks",
            json={
                "job_document_id": job["id"],
                "resume_document_id": resume["id"],
                "job_report_id": extraction.json()["id"],
                "mode": "mock",
            },
        )
        assert task_response.status_code == 202
        task = wait_for_task(client, task_response.json()["id"])
        assert task["status"] == "succeeded"
        events = client.get(f"/tasks/{task['id']}/events").json()
        assert not any(event["event_type"] == "step_started" and event["payload"].get("step") == "extract_requirements" for event in events)
