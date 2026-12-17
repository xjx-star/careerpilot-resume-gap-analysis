from __future__ import annotations

import json
import sqlite3
import time
import urllib.error
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from careerpilot.app import create_app
from careerpilot.models import JobRequirements
from careerpilot.role_collector import _load_source_policies, collect_from_config
from careerpilot.role_profiles import (
    ROLE_CATALOG,
    _extract_job_skills,
    _matches,
    build_role_profile,
    fetch_lever_board,
    make_snapshot_and_requirements,
    normalize_jsonl_record,
    profile_failure_reason,
)
from careerpilot.storage import SQLiteRepository

NOW = datetime(2026, 12, 17, 12, tzinfo=UTC)
POLICY = {
    "enabled": True,
    "source_id": "test-feed",
    "type": "jsonl",
    "job_host": "jobs.lever.co",
    "boards": ["acme", "beta", "gamma", "other"],
    "import_allowed": True,
    "excerpt_display_allowed": True,
    "permission_reference": "test fixture only",
}
ROOT = Path(__file__).resolve().parents[1]


def posting(
    index: int,
    *,
    company: str | None = None,
    title: str = "Java Backend Engineer Intern",
    level: str = "Internship",
    description: str = "## Requirements\nJava is required.\nMySQL is preferred.\n## Responsibilities\nBuild a Spring Boot REST API.",
    published_at: str | None = "2026-12-01T00:00:00Z",
    board: str | None = None,
    job_id: str | None = None,
) -> dict:
    board = board or ("acme", "beta", "gamma")[index % 3]
    job_id = job_id or f"test-{index}"
    company = company or ("Acme", "Beta", "Gamma")[index % 3]
    return normalize_jsonl_record(
        {
            "source_id": "test-feed",
            "source_job_id": f"{board}:{job_id}",
            "canonical_url": f"https://jobs.lever.co/{board}/{job_id}?tracking=ignored",
            "company": company,
            "title": title,
            "level": level,
            "published_at": published_at,
            "collected_at": "2026-12-17T00:00:00Z",
            "description": description,
        },
        POLICY,
    )


def sample_postings(count: int = 12) -> list[dict]:
    base = "## Requirements\nJava is required.\nMySQL is preferred.\n## Responsibilities\nBuild a Spring Boot REST API."
    return [posting(index, description=f"{base}\nRelease sample {index}.") for index in range(count)]


def publish_java_profile(repository: SQLiteRepository, records: list[dict]) -> dict:
    repository.initialize()
    repository.ingest_role_source_jobs(records)
    profile = build_role_profile("java_backend_intern", repository.list_role_source_jobs(), now=NOW)
    assert profile_failure_reason(profile) is None
    snapshot, analysis, _ = make_snapshot_and_requirements(profile)
    return repository.publish_role_profile(profile=profile, snapshot_content=snapshot, analysis=analysis)


def test_normalizer_enforces_permission_host_path_and_removes_contacts() -> None:
    record = posting(
        0,
        description="## Requirements\nJava is required. Contact hr@example.com or +1 415 555 2671.\n<script>alert(1)</script>",
    )
    assert record["canonical_url"] == "https://jobs.lever.co/acme/test-0"
    assert "hr@example.com" not in record["description"]
    assert "415 555" not in record["description"]
    assert "alert(1)" not in record["description"]

    for invalid_url in (
        "https://jobs.lever.co.evil.invalid/acme/test-0",
        "https://jobs.lever.co/acme/../test-0",
        "https://jobs.lever.co:8443/acme/test-0",
        "http://jobs.lever.co/acme/test-0",
    ):
        payload = {
            "source_id": "test-feed",
            "source_job_id": "acme:test-0",
            "canonical_url": invalid_url,
            "company": "Acme",
            "title": "Java Backend Engineer Intern",
            "level": "Internship",
            "description": "Java is required.",
        }
        with pytest.raises(ValueError, match="白名单"):
            normalize_jsonl_record(payload, POLICY)

    with pytest.raises(ValueError, match="许可依据"):
        normalize_jsonl_record(posting(1), {**POLICY, "permission_reference": ""})
    with pytest.raises(ValueError, match="原句展示许可"):
        normalize_jsonl_record(posting(1), {**POLICY, "excerpt_display_allowed": False})


def test_skill_rules_keep_alternatives_together_and_separate_javascript() -> None:
    source = posting(
        0,
        description=(
            "## Requirements\n"
            "JavaScript is preferred.\n"
            "Java or Go is required.\n"
            "## About us\nWe build Java products."
        ),
    )
    skills = _extract_job_skills(
        next(role for role in ROLE_CATALOG if role.id == "java_backend_intern"), source
    )
    assert _matches("Java", "JavaScript") is False
    choice = next(item for item in skills if item["skill_id"].startswith("choice:"))
    assert choice["skill_name"] == "Java 或 Go（任选其一）"
    assert choice["kind"] == "required"
    assert choice["relation"] == "alternative"
    java_intro = next(item for item in skills if item["skill_id"] == "java")
    assert java_intro["kind"] == "company_intro"

    profile = build_role_profile("java_backend_intern", [source], now=NOW)
    assert profile["sample_count"] == 1
    assert profile["skills"][0]["required_job_count"] == 1
    assert profile["skills"][0]["alternative_job_count"] == 1


def test_profile_counts_jobs_once_and_separates_unknown_and_excluded_dates() -> None:
    records = sample_postings(12)
    records[0]["description"] += "\nJava and Java are both mentioned."
    records.extend(
        [
            posting(30, published_at=None),
            posting(31, published_at="2026-10-10T00:00:00Z"),
            posting(32, title="Senior Java Backend Engineer", level="Full time"),
            posting(33, title="Web Frontend Intern", level="Internship"),
            posting(34, title="Senior Java Backend Engineer Intern", level="Internship"),
        ]
    )
    profile = build_role_profile("java_backend_intern", records, now=NOW)
    java = next(item for item in profile["skills"] if item["skill_id"] == "java")
    assert profile["sample_count"] == 12
    assert profile["company_count"] == 3
    assert profile["unknown_date_count"] == 1
    assert profile["excluded_counts"]["published_date_unknown"] == 1
    assert profile["excluded_counts"]["outside_60_day_window"] == 1
    assert profile["excluded_counts"]["role_or_level_mismatch"] == 3
    assert java["mention_job_count"] == 12
    assert java["required_job_count"] == 12
    assert java["company_count"] == 3


def test_import_deduplicates_same_company_text_but_keeps_other_companies(tmp_path: Path) -> None:
    repository = SQLiteRepository(tmp_path / "dedup.sqlite3")
    repository.initialize()
    first = posting(0, description="## Requirements\nJava is required.\nBuild service 1.")
    second_same_company = posting(
        10,
        company=first["company"],
        board="other",
        job_id="different-id",
        description="## Requirements\nJava is required.\nBuild service 1.",
    )
    other_company = posting(
        11,
        company="Different Company",
        board="other",
        job_id="different-company",
        description="## Requirements\nJava is required.\nBuild service 1.",
    )
    counts = repository.ingest_role_source_jobs([first, first, second_same_company, other_company])
    assert counts == {
        "inserted": 2,
        "updated": 0,
        "duplicate_source": 1,
        "duplicate_url": 0,
        "duplicate_text": 1,
    }
    assert len(repository.list_role_source_jobs()) == 2


def test_disabled_sources_make_no_network_request_and_board_config_is_allowlisted(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.setattr(
        "careerpilot.role_collector.fetch_lever_board",
        lambda *_args, **_kwargs: pytest.fail("disabled source must not make a network request"),
    )
    with pytest.raises(ValueError, match="未发出网络请求"):
        collect_from_config([])
    with pytest.raises(ValueError, match="没有来源同时确认"):
        collect_from_config([{
            "type": "lever",
            "enabled": True,
            "automatic_collection_allowed": True,
            "excerpt_display_allowed": False,
            "permission_reference": "official docs",
            "boards": ["shyftlabs"],
        }])

    bad_config = tmp_path / "role_sources.json"
    bad_config.write_text(json.dumps({"sources": [{
        "source_id": "lever",
        "type": "lever",
        "enabled": False,
        "boards": ["not-approved"],
    }]}), encoding="utf-8")
    with pytest.raises(ValueError, match="preconfigured allowlist"):
        _load_source_policies(bad_config)


def test_additive_role_schema_migration_freezes_existing_job_metadata(tmp_path: Path) -> None:
    database = tmp_path / "older-role-schema.sqlite3"
    connection = sqlite3.connect(database)
    connection.executescript(
        """
        CREATE TABLE role_source_jobs (
          id TEXT PRIMARY KEY, source_id TEXT, source_job_id TEXT, canonical_url TEXT,
          fingerprint TEXT, company TEXT, title TEXT, level TEXT, published_at TEXT,
          collected_at TEXT, description TEXT
        );
        CREATE TABLE role_profile_jobs (
          version_id TEXT, source_job_record_id TEXT, included_in_window INTEGER,
          PRIMARY KEY(version_id, source_job_record_id)
        );
        CREATE TABLE role_profile_skills (
          version_id TEXT, position INTEGER, skill_id TEXT, is_requirement INTEGER,
          skill_name TEXT, category TEXT, mention_job_count INTEGER, company_count INTEGER,
          required_job_count INTEGER, preferred_job_count INTEGER, optional_job_count INTEGER,
          company_intro_job_count INTEGER, typical_quote TEXT, PRIMARY KEY(version_id, skill_id)
        );
        CREATE TABLE role_profile_evidence (
          version_id TEXT, skill_id TEXT, source_job_record_id TEXT, evidence_kind TEXT,
          quote TEXT, included_in_window INTEGER,
          PRIMARY KEY(version_id, skill_id, source_job_record_id)
        );
        INSERT INTO role_source_jobs VALUES
          ('record-1', 'test-feed', 'acme:1', 'https://jobs.lever.co/acme/1', 'fp', 'Acme',
           'Java Backend Intern', 'Internship', '2026-12-01T00:00:00+00:00', '2026-12-17T00:00:00+00:00',
           'Java is required.');
        INSERT INTO role_profile_jobs VALUES ('version-1', 'record-1', 1);
        """
    )
    connection.close()

    repository = SQLiteRepository(database)
    repository.initialize()
    with repository._connect() as migrated:
        job_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(role_profile_jobs)")}
        skill_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(role_profile_skills)")}
        evidence_columns = {row["name"] for row in migrated.execute("PRAGMA table_info(role_profile_evidence)")}
        frozen = migrated.execute("SELECT company, title, canonical_url FROM role_profile_jobs").fetchone()
    assert {"company", "title", "canonical_url", "published_at"} <= job_columns
    assert "alternative_job_count" in skill_columns
    assert "relation" in evidence_columns
    assert tuple(frozen) == ("Acme", "Java Backend Intern", "https://jobs.lever.co/acme/1")


def test_agent_role_requires_agent_responsibility_and_sample_gate() -> None:
    python_only = posting(
        0,
        title="Python Developer Intern",
        description="## Requirements\nPython is required.\n## Responsibilities\nBuild Python scripts.",
    )
    agent_duty = posting(
        1,
        title="AI Application Intern",
        description="## Responsibilities\nBuild AI agent workflows that use tools.",
    )
    profile = build_role_profile("ai_agent_application_intern", [python_only, agent_duty], now=NOW)
    assert profile["sample_count"] == 1
    assert profile["excluded_counts"]["role_or_level_mismatch"] == 1
    assert profile_failure_reason(profile) is not None

    insufficient = build_role_profile("java_backend_intern", sample_postings(9), now=NOW)
    assert "9" in (profile_failure_reason(insufficient) or "")
    sufficient = build_role_profile("java_backend_intern", sample_postings(12), now=NOW)
    assert profile_failure_reason(sufficient) is None


class FakeResponse:
    def __init__(self, body: bytes, url: str):
        self.body = body
        self.url = url
        self.closed = False

    def geturl(self) -> str:
        return self.url

    def read(self, size: int) -> bytes:
        return self.body[:size]

    def close(self) -> None:
        self.closed = True


def test_lever_fetch_uses_bounded_transient_retry_and_stops_on_access_denial(monkeypatch) -> None:
    calls = []

    class Opener:
        def open(self, request, timeout):
            calls.append((request, timeout))
            if len(calls) == 1:
                raise urllib.error.HTTPError(request.full_url, 503, "unavailable", {}, None)
            payload = [{
                "id": "public-job-1",
                "text": "Java Backend Intern",
                "hostedUrl": "https://jobs.lever.co/shyftlabs/public-job-1?source=feed",
                "categories": {"company": "ShyftLabs", "commitment": "Internship"},
                "createdAt": 1796083200000,
                "descriptionPlain": "Java is required.",
            }]
            return FakeResponse(json.dumps(payload).encode(), request.full_url)

    monkeypatch.setattr("careerpilot.role_profiles.urllib.request.build_opener", lambda *_: Opener())
    waits = []
    records = fetch_lever_board("shyftlabs", minimum_interval_seconds=1.1, sleep=waits.append)
    assert len(calls) == 2
    assert calls[0][0].get_method() == "GET"
    assert calls[1][1] == 8.0
    assert records[0]["source_job_id"] == "shyftlabs:public-job-1"
    assert records[0]["canonical_url"].startswith("https://jobs.lever.co/")

    class ForbiddenOpener:
        def open(self, request, timeout):
            raise urllib.error.HTTPError(request.full_url, 403, "forbidden", {}, None)

    monkeypatch.setattr("careerpilot.role_profiles.urllib.request.build_opener", lambda *_: ForbiddenOpener())
    with pytest.raises(ValueError, match="HTTP 403"):
        fetch_lever_board("shyftlabs", sleep=lambda _: None)
    with pytest.raises(ValueError, match="allowlisted"):
        fetch_lever_board("not-approved-board", sleep=lambda _: None)


def test_versions_deduplicate_preserve_history_and_keep_user_edits_per_report(tmp_path: Path) -> None:
    repository = SQLiteRepository(tmp_path / "role-versions.sqlite3")
    records = sample_postings(12)
    published = publish_java_profile(repository, records)
    persisted_text = repository.list_role_source_jobs()[0]["description"]
    assert "Java is required." in persisted_text
    assert "Release sample" not in persisted_text
    old_version = published["version"]["version_id"]
    first = repository.create_role_report(role_id="java_backend_intern", mode="mock")
    second = repository.create_role_report(role_id="java_backend_intern", mode="mock")
    assert first["id"] != second["id"]
    assert first["job_document_id"] != second["job_document_id"]
    assert first["profile_version_id"] == second["profile_version_id"] == old_version
    changed_records = list(records)
    changed_records[0] = posting(
        0,
        company="Acme Renewed",
        title="Java Backend Engineer Intern - Reposted",
        description="## Requirements\nJava is preferred.\nMySQL is preferred.\n## Responsibilities\nBuild a refreshed Spring Boot REST API.",
    )
    changes = repository.ingest_role_source_jobs(changed_records)
    assert changes["duplicate_source"] == 11
    assert changes["updated"] == 1
    profile = build_role_profile("java_backend_intern", repository.list_role_source_jobs(), now=NOW)
    snapshot, analysis, _ = make_snapshot_and_requirements(profile)
    updated = repository.publish_role_profile(profile=profile, snapshot_content=snapshot, analysis=analysis)
    assert updated["version"]["version_id"] != old_version

    before = repository.get_report_role_evidence(first["id"])
    original_java = next(item for item in before if item["skill_id"] == "java")
    changed = JobRequirements.model_validate(first["analysis"])
    java_requirement = next(item for item in changed.requirements if item.name == "Java")
    java_requirement.name = "Java 服务端开发"
    repository.update_report_analysis(first["id"], changed)
    after = repository.get_report_role_evidence(first["id"])
    edited_java = next(item for item in after if item["skill_id"] == "java")
    assert edited_java["requirement_name"] == "Java 服务端开发"
    assert bool(edited_java["user_edited"]) is True
    assert edited_java["mention_job_count"] == original_java["mention_job_count"] == 12
    frozen_source = next(item for item in edited_java["evidence"] if item["source_url"].endswith("/acme/test-0"))
    assert frozen_source["company"] == "Acme"
    assert frozen_source["title"] == "Java Backend Engineer Intern"
    assert repository.get_report(first["id"])["profile_version_id"] == old_version

    repository.record_role_refresh_attempt(
        role_id="java_backend_intern", attempt_status="insufficient", sample_count=0,
        company_count=0, reason="test refresh failure",
    )
    assert repository.get_role_profile_status("java_backend_intern")["version"]["version_id"] != ""
    assert repository.create_role_report(role_id="java_backend_intern", mode="mock") is not None


def test_role_api_mock_flow_history_suggestions_and_export(tmp_path: Path) -> None:
    repository = SQLiteRepository(tmp_path / "role-api.sqlite3")
    publish_java_profile(repository, sample_postings(12))
    with TestClient(create_app(repository, env_file=tmp_path / "no-secrets.env")) as client:
        roles = client.get("/roles")
        assert roles.status_code == 200
        java_role = next(item for item in roles.json() if item["id"] == "java_backend_intern")
        assert java_role["available"] is True
        assert java_role["sample_count"] == 12
        assert java_role["company_count"] == 3

        assert client.post("/role-reports", json={"role_id": "unknown", "mode": "mock"}).status_code == 422
        assert client.post("/role-reports", json={"role_id": "java_backend_intern", "mode": "mock", "company": "forced"}).status_code == 422
        assert client.post("/role-reports", json={"role_id": "java_backend_intern", "mode": "live"}).status_code == 403

        report_response = client.post("/role-reports", json={"role_id": "java_backend_intern", "mode": "mock"})
        assert report_response.status_code == 201
        report = report_response.json()
        assert report["generation_method"] == "role_rules_v1"
        assert report["profile_version_id"]
        assert report["role_evidence"]
        bad_requirements = json.loads(json.dumps(report["analysis"]))
        bad_requirements["requirements"][0]["source_quote"] = "not an original source quote"
        assert client.put(f"/reports/{report['id']}/requirements", json=bad_requirements).status_code == 422

        edited = json.loads(json.dumps(report["analysis"]))
        edited["requirements"][0]["name"] += "（我已核对）"
        update = client.put(f"/reports/{report['id']}/requirements", json=edited)
        assert update.status_code == 200
        assert update.json()["user_edited"] is True
        assert update.json()["role_evidence"]

        resume_content = (ROOT / "data" / "samples" / "resume_sample.md").read_bytes()
        resume = client.post(
            "/documents",
            data={"kind": "resume"},
            files={"file": ("resume.md", resume_content, "text/markdown")},
        ).json()
        job = repository.get_report(report["id"], include_analysis=False)
        live_task = client.post("/tasks", json={
            "job_document_id": job["job_document_id"],
            "resume_document_id": resume["id"],
            "job_report_id": report["id"],
            "mode": "live",
        })
        assert live_task.status_code == 403
        task_response = client.post("/tasks", json={
            "job_document_id": job["job_document_id"],
            "resume_document_id": resume["id"],
            "job_report_id": report["id"],
            "mode": "mock",
        })
        assert task_response.status_code == 202
        task_id = task_response.json()["id"]
        for _ in range(100):
            task = client.get(f"/tasks/{task_id}").json()
            if task["status"] in {"succeeded", "failed", "cancelled"}:
                break
            time.sleep(0.02)
        assert task["status"] == "succeeded", task
        gap_id = task["result_gap_report_id"]
        detail = client.get(f"/gap-reports/{gap_id}")
        assert detail.status_code == 200
        assert len(detail.json()["role_suggestions"]) <= 3
        assert any(item["sources"] for item in detail.json()["role_suggestions"])
        export = client.get(f"/gap-reports/{gap_id}/export")
        assert export.status_code == 200
        assert "基于招聘样本的岗位参考" in export.text
        assert "https://jobs.lever.co/" in export.text


def test_stale_profile_is_disabled_and_failed_refresh_keeps_last_version(tmp_path: Path) -> None:
    repository = SQLiteRepository(tmp_path / "stale-role.sqlite3")
    publish_java_profile(repository, sample_postings(12))
    status = repository.get_role_profile_status("java_backend_intern")
    version_id = status["version"]["version_id"]
    repository.record_role_refresh_attempt(
        role_id="java_backend_intern", attempt_status="failed", reason="access denied"
    )
    assert repository.get_role_profile_status("java_backend_intern")["version"]["version_id"] == version_id
    with repository._connect() as connection:
        connection.execute(
            "UPDATE role_profile_versions SET created_at = ? WHERE id = ?",
            ((NOW - timedelta(days=31)).isoformat(), version_id),
        )
    with TestClient(create_app(repository, env_file=tmp_path / "no-secrets.env")) as client:
        role = next(item for item in client.get("/roles").json() if item["id"] == "java_backend_intern")
        assert role["available"] is False
        assert "超过 30 天" in role["reason"]
        assert client.post("/role-reports", json={"role_id": "java_backend_intern", "mode": "mock"}).status_code == 409
