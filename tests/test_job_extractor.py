import json
from pathlib import Path

import pytest

from careerpilot.extractor import ExtractionError, extract_job_requirements, parse_job_requirements
from careerpilot.llm_client import LiveModelConfig, MockModelClient, ModelConfigurationError

ROOT = Path(__file__).resolve().parents[1]


def test_mock_client_returns_contract_compliant_result() -> None:
    job_text = (ROOT / "data" / "samples" / "jd_backend_sample.md").read_text(encoding="utf-8")

    result = extract_job_requirements(job_text, MockModelClient())

    assert result.role_title == "后端开发实习生（匿名样例）"
    requirement_names = {item.name for item in result.requirements}
    assert "Python、Java 或 Go（至少一种）" in requirement_names
    assert {"FastAPI", "Git"} <= requirement_names
    assert "Python" not in requirement_names
    assert all(item.source_quote for item in result.requirements)


def test_unknown_input_does_not_create_fake_skill() -> None:
    result = extract_job_requirements("岗位描述没有明确技术关键词。", MockModelClient())

    assert result.requirements[0].importance == "unknown"
    assert result.requirements[0].name != "Python"


def test_parser_accepts_a_markdown_fence() -> None:
    payload = {
        "role_title": "测试岗位",
        "summary": "测试摘要",
        "requirements": [
            {
                "name": "Python",
                "category": "technical",
                "description": "使用 Python",
                "importance": "must_have",
                "source_quote": "熟悉 Python",
                "confidence": 0.9,
            }
        ],
        "missing_information": [],
    }

    result = parse_job_requirements("```json\n" + json.dumps(payload) + "\n```")

    assert result.role_title == "测试岗位"


def test_invalid_model_json_has_actionable_error() -> None:
    with pytest.raises(ExtractionError, match="JSON"):
        parse_job_requirements("这不是 JSON")


def test_empty_input_is_rejected() -> None:
    with pytest.raises(ExtractionError, match="empty"):
        extract_job_requirements("   ", MockModelClient())


def test_live_config_reports_missing_credentials(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in ("MODEL_API_KEY", "MODEL_NAME", "MODEL_CHAT_COMPLETIONS_URL"):
        monkeypatch.delenv(name, raising=False)

    with pytest.raises(ModelConfigurationError, match="MODEL_API_KEY"):
        LiveModelConfig.from_env()


def test_live_config_derives_endpoint_from_base_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MODEL_API_KEY", "test-key")
    monkeypatch.setenv("MODEL_NAME", "test-model")
    monkeypatch.setenv("MODEL_BASE_URL", "https://example.test/v1/")
    monkeypatch.delenv("MODEL_CHAT_COMPLETIONS_URL", raising=False)

    config = LiveModelConfig.from_env()

    assert config.endpoint == "https://example.test/v1/chat/completions"


def test_deepseek_project_defaults_are_represented_in_environment_template() -> None:
    template = (ROOT / ".env.example").read_text(encoding="utf-8")

    assert "MODEL_NAME=deepseek-v4-pro" in template
    assert "MODEL_BASE_URL=https://api.deepseek.com" in template


@pytest.mark.parametrize(
    "job_text",
    json.loads((ROOT / "tests" / "fixtures" / "job_descriptions.json").read_text(encoding="utf-8")),
)
def test_ten_input_samples_produce_valid_results(job_text: str) -> None:
    result = extract_job_requirements(job_text, MockModelClient())

    assert result.role_title
    assert result.requirements
