"""Run a small deterministic contract evaluation without calling a model API."""

from __future__ import annotations

import json
from pathlib import Path

from careerpilot.extractor import extract_job_requirements
from careerpilot.gap_analyzer import analyze_resume_gap
from careerpilot.llm_client import MockModelClient
from careerpilot.models import JobRequirements

ROOT = Path(__file__).resolve().parents[1]


def main() -> None:
    client = MockModelClient()
    resume = (ROOT / "data/samples/resume_sample.md").read_text(encoding="utf-8")
    cases = [(path.name, path.read_text(encoding="utf-8")) for path in sorted((ROOT / "data/samples").glob("jd_*.md"))]
    fixture_cases = json.loads(
        (ROOT / "tests/fixtures/job_descriptions.json").read_text(encoding="utf-8")
    )
    cases.extend((f"fixture-{index + 1}", text) for index, text in enumerate(fixture_cases))
    extraction_success = 0
    gap_success = 0
    requirement_count = 0
    supported_requirement_quotes = 0
    evidence_quotes = 0
    supported_evidence_quotes = 0
    structured_plan_success = 0
    plan_items = 0
    status_distribution = {"supported": 0, "partial": 0, "missing": 0, "unknown": 0}
    gold_cases = json.loads(
        (ROOT / "tests/fixtures/gold_gap_cases.json").read_text(encoding="utf-8")
    )
    gold_status_checked = 0
    gold_status_matches = 0
    gold_case_matches = 0

    for _, job in cases:
        requirements = extract_job_requirements(job, client)
        extraction_success += 1
        requirement_count += len(requirements.requirements)
        supported_requirement_quotes += sum(
            item.source_quote in job for item in requirements.requirements
        )
        gap = analyze_resume_gap(resume, requirements, client)
        gap_success += 1
        if len(gap.action_plan) == 4 and all(
            item.week in {1, 2, 3, 4}
            and item.steps
            and item.deliverable
            and item.acceptance_criteria
            and item.related_gap_names
            for item in gap.action_plan
        ):
            structured_plan_success += 1
        plan_items += len(gap.action_plan)
        for item in gap.items:
            status_distribution[item.status] += 1
            if item.evidence_quote is not None:
                evidence_quotes += 1
                supported_evidence_quotes += item.evidence_quote in resume

    for case in gold_cases:
        requirements = JobRequirements.model_validate(case["job_requirements"])
        gap = analyze_resume_gap(case["resume"], requirements, client)
        actual_statuses = {item.requirement_name: item.status for item in gap.items}
        expected_statuses = case["expected_statuses"]
        gold_status_checked += len(expected_statuses)
        gold_status_matches += sum(
            actual_statuses.get(name) == expected
            for name, expected in expected_statuses.items()
        )
        gold_case_matches += actual_statuses == expected_statuses

    total_cases = len(cases)
    result = {
        "cases": total_cases,
        "extraction_success_rate": extraction_success / total_cases if total_cases else 0,
        "gap_success_rate": gap_success / total_cases if total_cases else 0,
        "requirement_quote_support_rate": (
            supported_requirement_quotes / requirement_count if requirement_count else 0
        ),
        "evidence_quote_support_rate": (
            supported_evidence_quotes / evidence_quotes if evidence_quotes else 1
        ),
        "requirements_checked": requirement_count,
        "evidence_quotes_checked": evidence_quotes,
        "structured_four_week_plan_rate": structured_plan_success / total_cases if total_cases else 0,
        "plan_items_checked": plan_items,
        "status_distribution": status_distribution,
        "gold_cases": len(gold_cases),
        "gold_status_checked": gold_status_checked,
        "gold_status_accuracy": (
            gold_status_matches / gold_status_checked if gold_status_checked else 0
        ),
        "gold_case_accuracy": gold_case_matches / len(gold_cases) if gold_cases else 0,
        "gold_evaluation_mode": "manual_labels_with_mock_regression",
        "mode": "mock",
    }
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
