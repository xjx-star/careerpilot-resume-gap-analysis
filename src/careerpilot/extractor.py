"""Job-description extraction workflow."""

from __future__ import annotations

import json
import re

from .llm_client import ModelClient
from .models import JobRequirements
from .prompts import SYSTEM_PROMPT, build_user_prompt

MAX_JOB_DESCRIPTION_CHARS = 30_000


class ExtractionError(ValueError):
    """Raised when model output cannot satisfy the extraction contract."""


class ExtractionInputError(ExtractionError):
    """Raised before a model request when the input is invalid."""


def _remove_markdown_fence(raw_text: str) -> str:
    text = raw_text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    return fenced.group(1).strip() if fenced else text


def parse_job_requirements(raw_text: str) -> JobRequirements:
    """Parse strict JSON, with a narrow recovery for explanatory wrappers."""

    candidate = _remove_markdown_fence(raw_text)
    try:
        payload = json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start < 0 or end <= start:
            raise ExtractionError("model output did not contain a JSON object") from None
        try:
            payload = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError as exc:
            raise ExtractionError(f"model output contained invalid JSON: {exc.msg}") from exc

    try:
        return JobRequirements.model_validate(payload)
    except ValueError as exc:
        raise ExtractionError(f"model JSON did not match the data contract: {exc}") from exc


def validate_job_description(job_description: str) -> str:
    text = job_description.strip()
    if not text:
        raise ExtractionInputError("job description cannot be empty")
    if len(text) > MAX_JOB_DESCRIPTION_CHARS:
        raise ExtractionInputError(
            f"job description is too long: {len(text)} characters; "
            f"limit is {MAX_JOB_DESCRIPTION_CHARS}"
        )
    return text


def extract_job_requirements(job_description: str, client: ModelClient) -> JobRequirements:
    """Run one bounded extraction request and verify the cited source text."""

    text = validate_job_description(job_description)
    raw_result = client.complete(SYSTEM_PROMPT, build_user_prompt(text))
    result = parse_job_requirements(raw_result)
    for index, requirement in enumerate(result.requirements):
        if requirement.source_quote not in text:
            raise ExtractionError(
                f"requirement {index + 1}: source_quote was not found in the document"
            )
    return result
