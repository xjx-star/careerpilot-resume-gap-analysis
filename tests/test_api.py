from pathlib import Path

from fastapi.testclient import TestClient

from careerpilot.app import create_app
from careerpilot.storage import SQLiteRepository

ROOT = Path(__file__).resolve().parents[1]


def make_client(tmp_path: Path) -> TestClient:
    repository = SQLiteRepository(tmp_path / "careerpilot-test.sqlite3")
    return TestClient(create_app(repository, env_file=tmp_path / "no-local-secrets.env"))


def test_health_and_document_history(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        health = client.get("/health")
        assert health.status_code == 200
        assert health.json() == {"status": "ok"}

        content = (ROOT / "data" / "samples" / "jd_backend_sample.md").read_bytes()
        upload = client.post(
            "/documents",
            data={"kind": "job_description"},
            files={"file": ("backend.md", content, "text/markdown")},
        )
        assert upload.status_code == 201
        document = upload.json()
        assert document["kind"] == "job_description"
        assert document["char_count"] > 0

        documents = client.get("/documents")
        assert documents.status_code == 200
        assert len(documents.json()) == 1

        detail = client.get(f"/documents/{document['id']}")
        assert detail.status_code == 200
        assert "FastAPI" in detail.json()["content"]


def test_create_and_read_report_history(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        content = (ROOT / "data" / "samples" / "jd_ai_sample.md").read_bytes()
        upload = client.post(
            "/documents",
            data={"kind": "job_description"},
            files={"file": ("ai.md", content, "text/markdown")},
        )
        document_id = upload.json()["id"]

        created = client.post(
            "/reports",
            json={"job_document_id": document_id, "mode": "mock"},
        )
        assert created.status_code == 201
        report = created.json()
        assert report["requirement_count"] > 0

        history = client.get("/reports")
        assert history.status_code == 200
        assert len(history.json()) == 1

        detail = client.get(f"/reports/{report['id']}")
        assert detail.status_code == 200
        assert detail.json()["analysis"]["requirements"]


def test_invalid_upload_and_missing_records_are_safe(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        invalid_upload = client.post(
            "/documents",
            data={"kind": "job_description"},
            files={"file": ("notes.exe", b"not executable", "application/octet-stream")},
        )
        assert invalid_upload.status_code == 422

        assert client.get("/documents/not-found").status_code == 404
        assert client.get("/reports/not-found").status_code == 404


def test_unreferenced_documents_can_be_cleaned_but_referenced_documents_are_protected(
    tmp_path: Path,
) -> None:
    with make_client(tmp_path) as client:
        upload = client.post(
            "/documents",
            data={"kind": "job_description"},
            files={"file": ("job.txt", b"Python", "text/plain")},
        )
        document_id = upload.json()["id"]
        assert client.delete(f"/documents/{document_id}").status_code == 204
        assert client.get(f"/documents/{document_id}").status_code == 404

        upload = client.post(
            "/documents",
            data={"kind": "job_description"},
            files={"file": ("job.txt", b"Python", "text/plain")},
        )
        document_id = upload.json()["id"]
        report = client.post(
            "/reports", json={"job_document_id": document_id, "mode": "mock"}
        )
        assert report.status_code == 201
        protected = client.delete(f"/documents/{document_id}")
        assert protected.status_code == 409


def test_report_requires_a_job_description(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        content = (ROOT / "data" / "samples" / "resume_sample.md").read_bytes()
        upload = client.post(
            "/documents",
            data={"kind": "resume"},
            files={"file": ("resume.md", content, "text/markdown")},
        )

        response = client.post(
            "/reports",
            json={"job_document_id": upload.json()["id"], "mode": "mock"},
        )
        assert response.status_code == 422


def test_job_requirements_can_be_reviewed_and_edited_before_matching(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        content = (ROOT / "data" / "samples" / "jd_backend_sample.md").read_bytes()
        upload = client.post(
            "/documents",
            data={"kind": "job_description"},
            files={"file": ("backend.md", content, "text/markdown")},
        )
        report = client.post(
            "/reports", json={"job_document_id": upload.json()["id"], "mode": "mock"}
        ).json()
        detail = client.get(f"/reports/{report['id']}").json()
        payload = detail["analysis"]
        payload["summary"] = "用户确认后的岗位要求摘要"
        payload["requirements"][0]["name"] = "已确认的核心技术要求"

        updated = client.put(f"/reports/{report['id']}/requirements", json=payload)
        assert updated.status_code == 200
        assert updated.json()["analysis"]["summary"] == "用户确认后的岗位要求摘要"
        assert updated.json()["analysis"]["requirements"][0]["name"] == "已确认的核心技术要求"

        payload["requirements"][0]["source_quote"] = "这段内容不在岗位原文中"
        invalid = client.put(f"/reports/{report['id']}/requirements", json=payload)
        assert invalid.status_code == 422
