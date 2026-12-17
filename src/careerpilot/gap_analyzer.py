"""Evidence-backed resume-to-job gap analysis workflow."""

from __future__ import annotations

import json
import re

from .extractor import MAX_JOB_DESCRIPTION_CHARS, ExtractionInputError
from .llm_client import ModelClient
from .models import GapAnalysis, JobRequirements
from .prompts import GAP_SYSTEM_PROMPT, build_gap_user_prompt


class GapAnalysisError(ValueError):
    """Raised when model output cannot satisfy the gap-analysis contract."""


def _remove_markdown_fence(raw_text: str) -> str:
    text = raw_text.strip()
    fenced = re.fullmatch(r"```(?:json)?\s*(.*?)\s*```", text, flags=re.DOTALL | re.IGNORECASE)
    return fenced.group(1).strip() if fenced else text


def parse_gap_analysis(raw_text: str) -> GapAnalysis:
    """Parse strict JSON with the same narrow recovery as extraction."""

    candidate = _remove_markdown_fence(raw_text)
    try:
        payload = json.loads(candidate)
    except json.JSONDecodeError:
        start = candidate.find("{")
        end = candidate.rfind("}")
        if start < 0 or end <= start:
            raise GapAnalysisError("model output did not contain a JSON object") from None
        try:
            payload = json.loads(candidate[start : end + 1])
        except json.JSONDecodeError as exc:
            raise GapAnalysisError(f"model output contained invalid JSON: {exc.msg}") from exc

    try:
        return GapAnalysis.model_validate(payload)
    except ValueError as exc:
        raise GapAnalysisError(f"model JSON did not match the gap contract: {exc}") from exc


def validate_resume(resume: str) -> str:
    text = resume.strip()
    if not text:
        raise ExtractionInputError("resume cannot be empty")
    if len(text) > MAX_JOB_DESCRIPTION_CHARS:
        raise ExtractionInputError(
            f"resume is too long: {len(text)} characters; limit is {MAX_JOB_DESCRIPTION_CHARS}"
        )
    return text


def analyze_resume_gap(
    resume: str,
    job_requirements: JobRequirements,
    client: ModelClient,
) -> GapAnalysis:
    """Run one bounded comparison and verify both sides' source citations."""

    resume_text = validate_resume(resume)
    result = parse_gap_analysis(client.complete(GAP_SYSTEM_PROMPT, build_gap_user_prompt(resume_text, job_requirements)))
    if result.role_title != job_requirements.role_title:
        raise GapAnalysisError("gap report role_title must match the confirmed job analysis")
    if len(result.items) != len(job_requirements.requirements):
        raise GapAnalysisError("gap report must contain one item for every job requirement")
    expected_by_name = {item.name: item for item in job_requirements.requirements}
    actual_names = [item.requirement_name for item in result.items]
    if len(set(actual_names)) != len(actual_names) or set(actual_names) != set(expected_by_name):
        raise GapAnalysisError(
            "gap report must contain each confirmed requirement exactly once"
        )
    for index, item in enumerate(result.items):
        expected = expected_by_name[item.requirement_name]
        if item.category != expected.category or item.importance != expected.importance:
            raise GapAnalysisError(
                f"gap item {index + 1}: category or importance does not match the job analysis"
            )
        if item.requirement_quote != expected.source_quote:
            raise GapAnalysisError(
                f"gap item {index + 1}: requirement_quote does not match the confirmed job analysis"
            )
        if item.evidence_quote is not None and item.evidence_quote not in resume_text:
            raise GapAnalysisError(
                f"gap item {index + 1}: evidence_quote was not found in the resume"
            )
        if item.status in {"supported", "partial"} and not item.evidence_quote:
            raise GapAnalysisError(
                f"gap item {index + 1}: {item.status} status requires direct resume evidence"
            )
        if item.status == "missing" and item.evidence_quote is not None:
            raise GapAnalysisError(
                f"gap item {index + 1}: missing status cannot include resume evidence"
            )
    plan_weeks = [item.week for item in result.action_plan]
    if sorted(plan_weeks) != [1, 2, 3, 4]:
        raise GapAnalysisError(
            "action plan must contain exactly one item for each week from 1 to 4"
        )
    requirement_names = set(expected_by_name)
    for index, plan_item in enumerate(result.action_plan):
        unknown_gaps = set(plan_item.related_gap_names) - requirement_names
        if unknown_gaps:
            raise GapAnalysisError(
                f"action plan item {index + 1}: related_gap_names contain unknown requirements"
            )
    return result
