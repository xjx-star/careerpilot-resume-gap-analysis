"""Command-line entry point for the first-week extraction demo."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Mapping
from pathlib import Path

from .config import load_configuration
from .extractor import extract_job_requirements
from .llm_client import (
    MockModelClient,
    ModelClient,
    ModelConfigurationError,
    ModelRequestError,
    OpenAICompatibleClient,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Extract structured requirements from a job description"
    )
    parser.add_argument(
        "--file", required=True, type=Path, help="path to a UTF-8 text or Markdown file"
    )
    parser.add_argument("--mode", choices=("mock", "live", "auto"), default="mock")
    parser.add_argument("--output", type=Path, help="optional path for the JSON result")
    return parser


def build_client(mode: str, settings: Mapping[str, str] | None = None) -> ModelClient:
    if mode == "mock":
        return MockModelClient()
    if mode == "live":
        return OpenAICompatibleClient.from_env(settings)

    try:
        return OpenAICompatibleClient.from_env(settings)
    except ModelConfigurationError as exc:
        print(f"Live model unavailable; using explicit mock fallback: {exc}", file=sys.stderr)
        return MockModelClient()


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    try:
        job_text = args.file.read_text(encoding="utf-8")
        client = build_client(args.mode, load_configuration())
        result = extract_job_requirements(job_text, client)
        rendered = result.model_dump_json(indent=2)
        if args.output:
            args.output.parent.mkdir(parents=True, exist_ok=True)
            args.output.write_text(rendered + "\n", encoding="utf-8")
        print(rendered)
        return 0
    except (OSError, ValueError, ModelConfigurationError, ModelRequestError) as exc:
        print(f"CareerPilot extraction failed: {exc}", file=sys.stderr)
        return 2
