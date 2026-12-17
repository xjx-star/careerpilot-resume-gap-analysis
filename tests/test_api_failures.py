import io
import json
import os
import sqlite3
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from careerpilot.app import create_app
from careerpilot.document_parser import MAX_DOCUMENT_BYTES
from careerpilot.extractor import MAX_JOB_DESCRIPTION_CHARS, extract_job_requirements
from careerpilot.llm_client import MockModelClient
from careerpilot.storage import SQLiteRepository
from careerpilot.upload_limits import MAX_UPLOAD_REQUEST_BYTES


def upload_job(client: TestClient) -> str:
    result = client.post(
        "/documents",
        data={"kind": "job_description"},
        files={"file": ("job.txt", b"Python", "text/plain")},
    )
    assert result.status_code == 201
    return result.json()["id"]


def fake_config(tmp_path: Path) -> Path:
    path = tmp_path / ".env"
    path.write_text(
        "MODEL_API_KEY=fake-test-key\nMODEL_NAME=test-pro\n"
        "MODEL_BASE_URL=https://provider.example/v1\nALLOW_LIVE_MODE=true\n",
        encoding="utf-8",
    )
    return path


def model_response(*, fabricated: bool = False) -> bytes:
    payload = extract_job_requirements("Python", MockModelClient()).model_dump()
    if fabricated:
        payload["requirements"][0]["source_quote"] = "Java required"
    return json.dumps(
        {
            "choices": [
                {
                    "finish_reason": "stop",
                    "message": {
                        "content": json.dumps(payload),
                    },
                }
            ]
        }
    ).encode()


def test_api_loads_dotenv_and_saves_live_provenance(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = []

    def fake_urlopen(request, *, timeout):
        calls.append(request)
        assert request.full_url == "https://provider.example/v1/chat/completions"
        assert request.get_header("Authorization") == "Bearer fake-test-key"
        assert json.loads(request.data)["model"] == "test-pro"
        return io.BytesIO(model_response())

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    env_file = fake_config(tmp_path)
    repo = SQLiteRepository(tmp_path / "live.db")
    with TestClient(create_app(repo, env_file=env_file)) as client:
        document_id = upload_job(client)
        report = client.post("/reports", json={"job_document_id": document_id, "mode": "live"})
        assert report.status_code == 201
        assert report.json()["mode"] == "live"
        assert report.json()["model_name"] == "test-pro"
        details = client.get("/reports/" + report.json()["id"]).json()
        assert details["analysis"]["requirements"][0]["source_quote"] == "Python"
        assert "fake-test-key" not in report.text
        assert "MODEL_API_KEY" not in os.environ
    assert len(calls) == 1


@pytest.mark.parametrize("failure", ["http", "timeout", "invalid_json", "fabricated_quote"])
def test_provider_failures_do_not_save_reports_or_echo_keys(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure: str,
) -> None:
    def fake_urlopen(request, *, timeout):
        if failure == "http":
            raise urllib.error.HTTPError(
                request.full_url, 401, "denied", {}, io.BytesIO(b"rejected key: fake-test-key")
            )
        if failure == "timeout":
            raise TimeoutError("timeout")
        if failure == "invalid_json":
            return io.BytesIO(b"not json")
        return io.BytesIO(model_response(fabricated=True))

    monkeypatch.setattr(urllib.request, "urlopen", fake_urlopen)
    with TestClient(
        create_app(SQLiteRepository(tmp_path / "failure.db"), env_file=fake_config(tmp_path)),
        raise_server_exceptions=False,
    ) as client:
        response = client.post(
            "/reports", json={"job_document_id": upload_job(client), "mode": "live"}
        )
        assert response.status_code == 502
        assert "detail" in response.json()
        assert "fake-test-key" not in response.text
        assert client.get("/reports").json() == []


def test_api_validates_upload_size_and_job_length_before_storage(tmp_path: Path) -> None:
    with TestClient(
        create_app(SQLiteRepository(tmp_path / "uploads.db"), env_file=tmp_path / "absent.env")
    ) as client:
        for content, expected in (
            (b"x" * (MAX_DOCUMENT_BYTES + 1), 413),
            (b"x" * (MAX_JOB_DESCRIPTION_CHARS + 1), 422),
            (b"", 422),
        ):
            response = client.post(
                "/documents",
                data={"kind": "job_description"},
                files={"file": ("job.txt", content, "text/plain")},
            )
            assert response.status_code == expected
        assert client.get("/documents").json() == []


def test_chunked_upload_cannot_bypass_request_limit(tmp_path: Path) -> None:
    def parts():
        yield b'--boundary\r\nContent-Disposition: form-data; name="file"; filename="job.txt"\r\n\r\n'
        yield b"x" * (MAX_UPLOAD_REQUEST_BYTES + 1)
        yield b"\r\n--boundary--\r\n"

    with TestClient(
        create_app(SQLiteRepository(tmp_path / "chunked.db"), env_file=tmp_path / "absent.env")
    ) as client:
        response = client.post(
            "/documents",
            content=parts(),
            headers={"content-type": "multipart/form-data; boundary=boundary"},
        )
        assert response.status_code == 413
        assert client.get("/documents").json() == []


def test_mock_report_is_labelled_and_can_be_read_after_api_restart(tmp_path: Path) -> None:
    path = tmp_path / "restart.db"
    with TestClient(create_app(SQLiteRepository(path), env_file=tmp_path / "absent.env")) as client:
        response = client.post("/reports", json={"job_document_id": upload_job(client)})
        assert response.json()["mode"] == "mock"
        assert response.json()["model_name"] is None
        report_id = response.json()["id"]
    with TestClient(create_app(SQLiteRepository(path), env_file=tmp_path / "absent.env")) as client:
        history = client.get("/reports").json()
        assert len(history) == 1
        assert history[0]["id"] == report_id
        assert client.get("/reports/" + report_id).status_code == 200


def test_database_errors_have_an_actionable_api_response(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    repo = SQLiteRepository(tmp_path / "error.db")

    def fail():
        raise sqlite3.OperationalError("database locked")

    with TestClient(create_app(repo, env_file=tmp_path / "absent.env")) as client:
        monkeypatch.setattr(repo, "list_documents", fail)
        response = client.get("/documents")
        assert response.status_code == 503
        assert "database unavailable" in response.json()["detail"]


def test_app_creation_does_not_create_database(tmp_path: Path) -> None:
    path = tmp_path / "not-created.db"
    create_app(SQLiteRepository(path), env_file=tmp_path / "absent.env")
    assert not path.exists()


def test_public_mode_can_disable_live_model_calls(tmp_path: Path) -> None:
    env_file = tmp_path / "public.env"
    env_file.write_text("ALLOW_LIVE_MODE=false\n", encoding="utf-8")
    with TestClient(create_app(SQLiteRepository(tmp_path / "public.db"), env_file=env_file)) as client:
        assert client.get("/app-config").json() == {"allow_live_mode": False}
        response = client.post(
            "/reports", json={"job_document_id": upload_job(client), "mode": "live"}
        )
        assert response.status_code == 403
        assert "disabled" in response.json()["detail"]


def test_live_mode_is_disabled_by_default_for_shared_environments(tmp_path: Path) -> None:
    with TestClient(
        create_app(SQLiteRepository(tmp_path / "default-public.db"), env_file=tmp_path / "absent.env")
    ) as client:
        assert client.get("/app-config").json() == {"allow_live_mode": False}
