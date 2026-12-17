"""Structured data models used by the first extraction workflow."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Importance = Literal["must_have", "preferred", "unknown"]
DocumentKind = Literal["resume", "job_description", "learning_note", "project_note"]
GapStatus = Literal["supported", "partial", "missing", "unknown"]
TaskStatus = Literal["queued", "running", "succeeded", "failed", "cancelled"]


class Requirement(BaseModel):
    """One requirement extracted from a job description."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    name: str = Field(min_length=1)
    category: str = Field(min_length=1)
    description: str = Field(min_length=1)
    importance: Importance
    source_quote: str = Field(min_length=1)
    confidence: float | None = Field(default=None, ge=0.0, le=1.0)


class JobRequirements(BaseModel):
    """The complete structured result for one job description."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    role_title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    requirements: list[Requirement] = Field(min_length=1)
    missing_information: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def require_unique_requirement_names(self) -> "JobRequirements":
        """Keep the user-reviewable requirement list addressable by name."""

        names = [item.name for item in self.requirements]
        if len(names) != len(set(names)):
            raise ValueError("requirement names must be unique")
        return self


class DocumentRecord(BaseModel):
    """Metadata for a document stored in SQLite."""

    id: str = Field(min_length=1)
    kind: DocumentKind
    source_name: str = Field(min_length=1)
    mime_type: str = Field(min_length=1)
    size_bytes: int = Field(ge=0)
    char_count: int = Field(ge=0)
    created_at: datetime


class DocumentDetail(DocumentRecord):
    """A document record including normalized text content."""

    content: str


class ReportRecord(BaseModel):
    """Summary of one saved extraction report."""

    id: str = Field(min_length=1)
    job_document_id: str = Field(min_length=1)
    role_title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    requirement_count: int = Field(ge=1)
    created_at: datetime
    mode: Literal["mock", "live", "unknown"] = "unknown"
    model_name: str | None = None
    role_id: str | None = None
    profile_version_id: str | None = None
    generation_method: str = "model_extraction"
    user_edited: bool = False


class RoleSourceEvidence(BaseModel):
    company: str
    title: str
    source_url: str
    published_at: str | None = None
    kind: str
    relation: str = "single"
    quote: str
    included_in_window: bool


class RoleRequirementEvidence(BaseModel):
    skill_id: str
    is_requirement: bool = True
    requirement_name: str
    source_quote: str
    mention_job_count: int = Field(ge=0)
    sample_count: int = Field(ge=0)
    company_count: int = Field(ge=0)
    required_job_count: int = Field(ge=0)
    preferred_job_count: int = Field(ge=0)
    optional_job_count: int = Field(ge=0)
    alternative_job_count: int = Field(ge=0)
    company_intro_job_count: int = Field(ge=0)
    user_edited: bool = False
    evidence: list[RoleSourceEvidence] = Field(default_factory=list)


class RoleCatalogItem(BaseModel):
    id: str
    name: str
    scope: str = "实习"
    sample_count: int = Field(ge=0)
    unknown_date_count: int = Field(ge=0)
    company_count: int = Field(ge=0)
    updated_at: datetime | None = None
    available: bool
    reason: str | None = None
    warning: str | None = None


class ReportDetail(ReportRecord):
    """A saved report including its structured analysis."""

    analysis: JobRequirements
    role_evidence: list[RoleRequirementEvidence] = Field(default_factory=list)


class GapItem(BaseModel):
    """One evidence-backed comparison between a requirement and a resume."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    requirement_name: str = Field(min_length=1)
    category: str = Field(min_length=1)
    importance: Importance
    status: GapStatus
    requirement_quote: str = Field(min_length=1)
    evidence_quote: str | None = None
    assessment: str = Field(min_length=1)
    next_action: str = Field(min_length=1)


class ActionPlanItem(BaseModel):
    """One concrete, verifiable action in the four-week plan."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    week: int = Field(ge=1, le=4)
    title: str = Field(min_length=1)
    goal: str = Field(min_length=1)
    steps: list[str] = Field(min_length=1)
    deliverable: str = Field(min_length=1)
    acceptance_criteria: str = Field(min_length=1)
    related_gap_names: list[str] = Field(min_length=1)


class GapAnalysis(BaseModel):
    """Structured, explainable resume-to-job gap analysis."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    role_title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    items: list[GapItem] = Field(min_length=1)
    action_plan: list[ActionPlanItem] = Field(min_length=1)

    @model_validator(mode="before")
    @classmethod
    def migrate_legacy_action_plan(cls, value: object) -> object:
        """Allow old locally saved reports to remain readable after the contract upgrade."""

        if not isinstance(value, dict):
            return value
        action_plan = value.get("action_plan")
        if not isinstance(action_plan, list) or not any(isinstance(item, str) for item in action_plan):
            return value
        value = dict(value)
        value["action_plan"] = [
            {
                "week": min(index, 4),
                "title": f"补强任务 {index}",
                "goal": action,
                "steps": [action],
                "deliverable": "一份可放入项目仓库或简历的结果记录",
                "acceptance_criteria": "完成后能提供链接、截图或测试结果作为证据",
                "related_gap_names": ["历史报告中的待补强项"],
            }
            for index, action in enumerate(action_plan, 1)
        ]
        return value


class GapReportRecord(BaseModel):
    """Summary of one saved resume-to-job gap report."""

    id: str = Field(min_length=1)
    job_report_id: str = Field(min_length=1)
    resume_document_id: str = Field(min_length=1)
    role_title: str = Field(min_length=1)
    summary: str = Field(min_length=1)
    item_count: int = Field(ge=1)
    created_at: datetime
    mode: Literal["mock", "live", "unknown"] = "unknown"
    model_name: str | None = None
    contract_version: int = Field(default=1, ge=1)
    role_id: str | None = None
    profile_version_id: str | None = None
    generation_method: str = "mock_resume_analysis"
    profile_generation_method: str | None = None
    profile_user_edited: bool = False


class RoleSuggestion(BaseModel):
    requirement_name: str
    requirement_quote: str
    status: GapStatus
    sample_count: int = Field(ge=0)
    mention_job_count: int = Field(ge=0)
    company_count: int = Field(ge=0)
    sample_basis: str
    resume_evidence: str
    suggested_location: str
    suggestion: str
    verification: str
    sources: list[RoleSourceEvidence] = Field(default_factory=list)


class GapReportDetail(GapReportRecord):
    """A saved gap report including all comparison items."""

    analysis: GapAnalysis
    profile_updated_at: datetime | None = None
    profile_sample_count: int | None = None
    profile_company_count: int | None = None
    role_suggestions: list[RoleSuggestion] = Field(default_factory=list)


class TaskRecord(BaseModel):
    """Durable state for one background analysis task."""

    id: str = Field(min_length=1)
    job_document_id: str = Field(min_length=1)
    resume_document_id: str = Field(min_length=1)
    mode: Literal["mock", "live"]
    status: TaskStatus
    current_step: str
    step_index: int = Field(ge=0)
    attempts: int = Field(ge=0)
    checkpoint: dict = Field(default_factory=dict)
    result_gap_report_id: str | None = None
    error_type: str | None = None
    error_message: str | None = None
    started_at: datetime | None = None
    deadline_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class TaskEvent(BaseModel):
    """Append-only event emitted by a background task."""

    id: int = Field(ge=1)
    task_id: str = Field(min_length=1)
    sequence: int = Field(ge=1)
    event_type: str = Field(min_length=1)
    payload: dict = Field(default_factory=dict)
    created_at: datetime
