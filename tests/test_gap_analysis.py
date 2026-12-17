from pathlib import Path

from fastapi.testclient import TestClient

from careerpilot.app import create_app
from careerpilot.gap_analyzer import GapAnalysisError, analyze_resume_gap
from careerpilot.llm_client import MockModelClient
from careerpilot.models import JobRequirements, Requirement
from careerpilot.storage import SQLiteRepository

ROOT = Path(__file__).resolve().parents[1]


def make_client(tmp_path: Path) -> TestClient:
    repository = SQLiteRepository(tmp_path / "careerpilot-gap-test.sqlite3")
    return TestClient(create_app(repository, env_file=tmp_path / "no-local-secrets.env"))


def upload(client: TestClient, filename: str, kind: str) -> dict:
    content = (ROOT / "data" / "samples" / filename).read_bytes()
    response = client.post(
        "/documents",
        data={"kind": kind},
        files={"file": (filename, content, "text/markdown")},
    )
    assert response.status_code == 201
    return response.json()


def test_gap_report_compares_job_and_resume_with_mock_mode(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        job = upload(client, "jd_backend_sample.md", "job_description")
        resume = upload(client, "resume_sample.md", "resume")
        extraction = client.post(
            "/reports", json={"job_document_id": job["id"], "mode": "mock"}
        )
        assert extraction.status_code == 201

        created = client.post(
            "/gap-reports",
            json={
                "job_report_id": extraction.json()["id"],
                "resume_document_id": resume["id"],
                "mode": "mock",
            },
        )
        assert created.status_code == 201
        gap_report = created.json()
        assert gap_report["item_count"] == extraction.json()["requirement_count"]
        assert gap_report["contract_version"] == 2

        detail = client.get(f"/gap-reports/{gap_report['id']}")
        assert detail.status_code == 200
        body = detail.json()
        assert body["analysis"]["items"]
        assert body["analysis"]["items"][0]["requirement_quote"]

        export = client.get(f"/gap-reports/{gap_report['id']}/export")
        assert export.status_code == 200
        assert "text/markdown" in export.headers["content-type"]
        assert "Content-Disposition" in export.headers
        assert "简历差距分析" in export.text
        assert "行动计划" in export.text

        deleted = client.delete(f"/gap-reports/{gap_report['id']}")
        assert deleted.status_code == 204
        assert client.get(f"/gap-reports/{gap_report['id']}").status_code == 404
        assert client.get("/gap-reports").json() == []


def test_requirements_cannot_change_after_gap_report_exists(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        job = upload(client, "jd_backend_sample.md", "job_description")
        resume = upload(client, "resume_sample.md", "resume")
        extraction = client.post(
            "/reports", json={"job_document_id": job["id"], "mode": "mock"}
        )
        assert extraction.status_code == 201
        gap = client.post(
            "/gap-reports",
            json={
                "job_report_id": extraction.json()["id"],
                "resume_document_id": resume["id"],
                "mode": "mock",
            },
        )
        assert gap.status_code == 201

        original = client.get(f"/reports/{extraction.json()['id']}").json()
        changed = dict(original["analysis"])
        changed["summary"] = "不应保存的修改"
        response = client.put(
            f"/reports/{extraction.json()['id']}/requirements",
            json=changed,
        )
        assert response.status_code == 409
        assert "gap report" in response.json()["detail"]
        assert client.get(f"/reports/{extraction.json()['id']}").json()["analysis"] == original["analysis"]


def test_deep_delete_removes_unshared_sources_and_history(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        job = upload(client, "jd_backend_sample.md", "job_description")
        resume = upload(client, "resume_sample.md", "resume")
        extraction = client.post(
            "/reports", json={"job_document_id": job["id"], "mode": "mock"}
        )
        gap = client.post(
            "/gap-reports",
            json={
                "job_report_id": extraction.json()["id"],
                "resume_document_id": resume["id"],
                "mode": "mock",
            },
        )
        assert gap.status_code == 201

        deleted = client.delete(f"/gap-reports/{gap.json()['id']}/data")
        assert deleted.status_code == 204
        assert client.get(f"/gap-reports/{gap.json()['id']}").status_code == 404
        assert client.get(f"/reports/{extraction.json()['id']}").status_code == 404
        assert client.get("/documents").json() == []


def test_deep_delete_keeps_shared_source_data(tmp_path: Path) -> None:
    with make_client(tmp_path) as client:
        job = upload(client, "jd_backend_sample.md", "job_description")
        resume = upload(client, "resume_sample.md", "resume")
        extraction = client.post(
            "/reports", json={"job_document_id": job["id"], "mode": "mock"}
        )
        payload = {
            "job_report_id": extraction.json()["id"],
            "resume_document_id": resume["id"],
            "mode": "mock",
        }
        first = client.post("/gap-reports", json=payload)
        second = client.post("/gap-reports", json=payload)
        assert first.status_code == 201
        assert second.status_code == 201

        deleted = client.delete(f"/gap-reports/{first.json()['id']}/data")
        assert deleted.status_code == 204
        assert client.get(f"/gap-reports/{second.json()['id']}").status_code == 200
        assert client.get(f"/reports/{extraction.json()['id']}").status_code == 200
        assert len(client.get("/documents").json()) == 2


def test_gap_analysis_rejects_model_evidence_not_in_resume() -> None:
    requirements = JobRequirements(
        role_title="后端开发实习生",
        summary="测试岗位",
        requirements=[
            Requirement(
                name="Python",
                category="technical",
                description="使用 Python",
                importance="must_have",
                source_quote="熟悉 Python",
                confidence=1.0,
            )
        ],
    )

    class BadClient:
        def complete(self, system_prompt: str, user_prompt: str) -> str:
            del system_prompt, user_prompt
            return (
                '{"role_title":"后端开发实习生","summary":"测试",'
                '"items":[{"requirement_name":"Python","category":"technical",'
                '"importance":"must_have","status":"supported",'
                '"requirement_quote":"熟悉 Python","evidence_quote":"虚构经历",'
                '"assessment":"有证据","next_action":"补充结果"}],'
                '"action_plan":["补充结果"]}'
            )

    try:
        analyze_resume_gap("简历没有 Python 证据", requirements, BadClient())
    except GapAnalysisError as exc:
        assert "evidence_quote" in str(exc)
    else:
        raise AssertionError("invalid model evidence should be rejected")


def test_gap_analysis_rejects_supported_without_evidence() -> None:
    requirements = JobRequirements(
        role_title="后端开发实习生",
        summary="测试岗位",
        requirements=[
            Requirement(
                name="Python",
                category="technical",
                description="使用 Python",
                importance="must_have",
                source_quote="熟悉 Python",
                confidence=1.0,
            )
        ],
    )

    class BadClient:
        def complete(self, system_prompt: str, user_prompt: str) -> str:
            del system_prompt, user_prompt
            return (
                '{"role_title":"后端开发实习生","summary":"测试",'
                '"items":[{"requirement_name":"Python","category":"technical",'
                '"importance":"must_have","status":"supported",'
                '"requirement_quote":"熟悉 Python","evidence_quote":null,'
                '"assessment":"有证据","next_action":"补充结果"}],'
                '"action_plan":[{"week":1,"title":"补充证据","goal":"完成验证",'
                '"steps":["完成练习"],"deliverable":"测试记录",'
                '"acceptance_criteria":"测试通过","related_gap_names":["Python"]}]}'
            )

    try:
        analyze_resume_gap("简历没有 Python 证据", requirements, BadClient())
    except GapAnalysisError as exc:
        assert "requires direct resume evidence" in str(exc)
    else:
        raise AssertionError("supported without evidence should be rejected")


def test_gap_analysis_rejects_duplicate_or_mismatched_requirement_items() -> None:
    requirements = JobRequirements(
        role_title="后端开发实习生",
        summary="测试岗位",
        requirements=[
            Requirement(
                name="Python",
                category="technical",
                description="使用 Python",
                importance="must_have",
                source_quote="熟悉 Python",
                confidence=1.0,
            ),
            Requirement(
                name="Git",
                category="technical",
                description="能够使用 Git",
                importance="must_have",
                source_quote="熟悉 Git",
                confidence=1.0,
            ),
        ],
    )

    class BadClient:
        def complete(self, system_prompt: str, user_prompt: str) -> str:
            del system_prompt, user_prompt
            item = (
                '{"requirement_name":"Python","category":"technical",'
                '"importance":"must_have","status":"supported",'
                '"requirement_quote":"熟悉 Python","evidence_quote":"项目使用 Python。",'
                '"assessment":"有证据","next_action":"补充结果"}'
            )
            return (
                '{"role_title":"后端开发实习生","summary":"测试",'
                f'"items":[{item},{item}],'
                '"action_plan":[{"week":1,"title":"补充证据","goal":"完成验证",'
                '"steps":["完成练习"],"deliverable":"测试记录",'
                '"acceptance_criteria":"测试通过","related_gap_names":["Python"]}]}'
            )

    try:
        analyze_resume_gap("项目使用 Python。", requirements, BadClient())
    except GapAnalysisError as exc:
        assert "each confirmed requirement exactly once" in str(exc)
    else:
        raise AssertionError("duplicate requirement items should be rejected")


def test_gap_analysis_rejects_incomplete_action_plan() -> None:
    requirements = JobRequirements(
        role_title="后端开发实习生",
        summary="测试岗位",
        requirements=[
            Requirement(
                name="Python",
                category="technical",
                description="使用 Python",
                importance="must_have",
                source_quote="熟悉 Python",
                confidence=1.0,
            )
        ],
    )

    class BadClient:
        def complete(self, system_prompt: str, user_prompt: str) -> str:
            del system_prompt, user_prompt
            return (
                '{"role_title":"后端开发实习生","summary":"测试",'
                '"items":[{"requirement_name":"Python","category":"technical",'
                '"importance":"must_have","status":"supported",'
                '"requirement_quote":"熟悉 Python","evidence_quote":"项目使用 Python。",'
                '"assessment":"有证据","next_action":"补充结果"}],'
                '"action_plan":[{"week":1,"title":"补充证据","goal":"完成验证",'
                '"steps":["完成练习"],"deliverable":"测试记录",'
                '"acceptance_criteria":"测试通过","related_gap_names":["Python"]}]}'
            )

    try:
        analyze_resume_gap("项目使用 Python。", requirements, BadClient())
    except GapAnalysisError as exc:
        assert "exactly one item for each week" in str(exc)
    else:
        raise AssertionError("incomplete action plans should be rejected")


def test_mock_gap_client_is_deterministic() -> None:
    requirements = JobRequirements(
        role_title="后端开发实习生",
        summary="测试岗位",
        requirements=[
            Requirement(
                name="Python",
                category="technical",
                description="使用 Python",
                importance="must_have",
                source_quote="熟悉 Python",
                confidence=1.0,
            )
        ],
    )
    result = analyze_resume_gap("项目使用 Python。", requirements, MockModelClient())
    assert result.items[0].status == "supported"
    assert len(result.action_plan) == 4
    assert result.action_plan[0].week == 1
    assert result.action_plan[0].deliverable
    assert result.action_plan[0].acceptance_criteria


def test_mock_gap_client_covers_partial_and_unknown_states() -> None:
    requirements = JobRequirements(
        role_title="后端开发实习生",
        summary="测试岗位",
        requirements=[
            Requirement(
                name="Docker",
                category="technical",
                description="了解 Docker",
                importance="preferred",
                source_quote="了解 Docker",
                confidence=0.8,
            ),
            Requirement(
                name="团队协作",
                category="communication",
                description="参与团队项目",
                importance="unknown",
                source_quote="参与团队项目",
                confidence=0.5,
            ),
        ],
    )
    result = analyze_resume_gap("项目使用 Docker 基础。", requirements, MockModelClient())
    assert [item.status for item in result.items] == ["partial", "unknown"]
    assert result.items[0].evidence_quote == "项目使用 Docker 基础。"
    assert all(item.related_gap_names for item in result.action_plan)
