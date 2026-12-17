import urllib.request

import pytest


@pytest.fixture(autouse=True)
def isolated_model_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests cannot inherit paid credentials or make accidental model requests."""

    for name in (
        "MODEL_API_KEY",
        "OPENAI_API_KEY",
        "MODEL_NAME",
        "OPENAI_MODEL",
        "MODEL_BASE_URL",
        "MODEL_CHAT_COMPLETIONS_URL",
        "MODEL_TIMEOUT_SECONDS",
        "DATABASE_URL",
    ):
        monkeypatch.delenv(name, raising=False)

    def no_network(*args, **kwargs):
        raise AssertionError("model HTTP requests must be explicitly stubbed in tests")

    monkeypatch.setattr(urllib.request, "urlopen", no_network)
