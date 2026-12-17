"""Load project settings without modifying the process environment."""

import os
from pathlib import Path

from dotenv import dotenv_values

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def load_configuration(env_file: Path | None = None) -> dict[str, str]:
    """Explicit environment variables override the project's local .env."""

    selected_file = env_file or PROJECT_ROOT / ".env"
    values = {
        key: value for key, value in dotenv_values(selected_file).items() if value is not None
    }
    return {**values, **os.environ}
