import os
from pathlib import Path

import pytest

from careerpilot.config import PROJECT_ROOT, load_configuration
from careerpilot.llm_client import LiveModelConfig, ModelConfigurationError
from careerpilot.storage import database_path_from_env


def settings() -> dict[str, str]:
    return {
        "MODEL_API_KEY": "fake-test-key",
        "MODEL_NAME": "test-model",
        "MODEL_BASE_URL": "https://provider.example/v1",
    }


def test_file_configuration_and_environment_precedence(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    path = tmp_path / ".env"
    path.write_text("MODEL_NAME=from-file\nMODEL_API_KEY=fake-test-key\n", encoding="utf-8")
    monkeypatch.setenv("MODEL_NAME", "from-process")
    loaded = load_configuration(path)
    assert loaded["MODEL_NAME"] == "from-process"
    assert loaded["MODEL_API_KEY"] == "fake-test-key"
    assert "MODEL_API_KEY" not in os.environ


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "invalid"])
def test_timeout_must_be_positive_and_finite(value: str) -> None:
    with pytest.raises(ModelConfigurationError):
        LiveModelConfig.from_env({**settings(), "MODEL_TIMEOUT_SECONDS": value})


@pytest.mark.parametrize(
    "value",
    [
        "not-a-url",
        "file:///secret",
        "https://provider.example:abc/v1",
        "https://name:password@provider.example/v1",
        "https://provider.example/?key=secret",
    ],
)
def test_endpoint_validation(value: str) -> None:
    with pytest.raises(ModelConfigurationError):
        LiveModelConfig.from_env({**settings(), "MODEL_BASE_URL": value})


def test_config_repr_does_not_expose_credentials() -> None:
    assert "fake-test-key" not in repr(LiveModelConfig.from_env(settings()))


def test_database_location_does_not_change_with_working_directory(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.chdir(tmp_path)
    path = database_path_from_env({"DATABASE_URL": "sqlite:///./runtime/careerpilot.db"})
    assert path == PROJECT_ROOT / "runtime" / "careerpilot.db"


def test_openai_aliases_and_explicit_endpoint_take_precedence() -> None:
    config = LiveModelConfig.from_env(
        {
            "MODEL_API_KEY": " ",
            "OPENAI_API_KEY": "fake-alias",
            "OPENAI_MODEL": "model",
            "MODEL_CHAT_COMPLETIONS_URL": "https://provider.example/custom-endpoint",
        }
    )
    assert config.api_key == "fake-alias"
    assert config.endpoint == "https://provider.example/custom-endpoint"
