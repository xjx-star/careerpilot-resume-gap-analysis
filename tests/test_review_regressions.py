import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from careerpilot.app import create_app
from careerpilot.extractor import ExtractionError, extract_job_requirements
from careerpilot.llm_client import MockModelClient
from careerpilot.storage import SQLiteRepository


def test_api_missing_live_config_returns_explained_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("MODEL_API_KEY", "OPENAI_API_KEY", "MODEL_NAME", "OPENAI_MODEL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("ALLOW_LIVE_MODE", "true")
    with TestClient(
        create_app(
            SQLiteRepository(tmp_path / "missing-config.db"), env_file=tmp_path / "absent.env"
        ),
        raise_server_exceptions=False,
    ) as client:
        uploaded = client.post(
            "/documents",
            data={"kind": "job_description"},
            files={"file": ("job.txt", b"Python", "text/plain")},
        )
        response = client.post(
            "/reports", json={"job_document_id": uploaded.json()["id"], "mode": "live"}
        )
        assert response.status_code == 503
        assert "configuration" in response.json()["detail"]
        assert client.get("/reports").json() == []


def test_in_memory_repository_retains_documents_across_operations() -> None:
    repo = SQLiteRepository(":memory:")
    repo.initialize()
    saved = repo.add_document(
        kind="job_description",
        source_name="job.txt",
        mime_type="text/plain",
        size_bytes=6,
        content="Python",
    )
    assert repo.get_document(saved["id"])["content"] == "Python"
    assert len(repo.list_documents()) == 1
    repo.close()


def test_extractor_rejects_a_quote_that_does_not_exist_in_source() -> None:
    payload = extract_job_requirements("熟悉 Python。", MockModelClient()).model_dump()
    payload["requirements"][0]["source_quote"] = "具备十年 Python 工作经验。"

    class FabricatedQuoteClient:
        def complete(self, system_prompt: str, user_prompt: str) -> str:
            return json.dumps(payload, ensure_ascii=False)

    with pytest.raises(ExtractionError, match="source_quote"):
        extract_job_requirements("熟悉 Python。", FabricatedQuoteClient())


def test_repository_closes_each_file_connection(tmp_path: Path) -> None:
    import sqlite3

    repo = SQLiteRepository(tmp_path / "closed.db")
    with repo._connect() as connection:
        connection.execute("SELECT 1")
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")
