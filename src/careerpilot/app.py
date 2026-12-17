"""FastAPI application for document upload and report history."""

from __future__ import annotations

import re
import sqlite3
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import FastAPI, File, Form, HTTPException, Query, Request, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from starlette.concurrency import run_in_threadpool
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse, RedirectResponse
from starlette.staticfiles import StaticFiles

from .auth import (
    SESSION_COOKIE,
    hash_password,
    hash_session_token,
    new_session_token,
    public_user,
    session_expiry,
    verify_password,
)
from .config import load_configuration
from .display_privacy import redact_display_payload, redact_display_text
from .document_parser import (
    MAX_DOCUMENT_BYTES,
    DocumentParseError,
    DocumentTooLargeError,
    parse_document,
)
from .extractor import (
    ExtractionError,
    ExtractionInputError,
    extract_job_requirements,
    validate_job_description,
)
from .gap_analyzer import GapAnalysisError, analyze_resume_gap
from .llm_client import (
    MockModelClient,
    ModelConfigurationError,
    ModelRequestError,
    OpenAICompatibleClient,
)
from .models import (
    DocumentDetail,
    DocumentKind,
    DocumentRecord,
    GapReportDetail,
    GapReportRecord,
    JobRequirements,
    ReportDetail,
    ReportRecord,
    RoleCatalogItem,
    RoleSourceEvidence,
    RoleSuggestion,
    TaskEvent,
    TaskRecord,
)
from .report_export import render_gap_report_markdown
from .role_profiles import (
    PROFILE_MAX_AGE_DAYS,
    ROLE_CATALOG,
    SAMPLE_WINDOW_DAYS,
)
from .storage import SQLiteRepository
from .task_runner import TaskRunner
from .upload_limits import UploadSizeLimitMiddleware

STATIC_DIR = Path(__file__).resolve().parent / "static"


class ReportCreateRequest(BaseModel):
    job_document_id: str = Field(min_length=1)
    mode: Literal["mock", "live"] = "mock"


class GapReportCreateRequest(BaseModel):
    job_report_id: str = Field(min_length=1)
    resume_document_id: str = Field(min_length=1)
    mode: Literal["mock", "live"] = "mock"


class TaskCreateRequest(BaseModel):
    job_document_id: str = Field(min_length=1)
    resume_document_id: str = Field(min_length=1)
    mode: Literal["mock", "live"] = "mock"
    job_report_id: str | None = Field(default=None, min_length=1)


class RoleReportCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    role_id: str = Field(min_length=1, max_length=80)
    mode: Literal["mock", "live"] = "mock"


class AuthRegisterRequest(BaseModel):
    username: str = Field(min_length=2, max_length=24)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=8, max_length=128)
    password_confirm: str = Field(min_length=8, max_length=128)


class AuthLoginRequest(BaseModel):
    identifier: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=128)


def live_mode_allowed(settings: dict[str, str]) -> bool:
    return settings.get("ALLOW_LIVE_MODE", "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def create_app(
    repository: SQLiteRepository | None = None,
    *,
    env_file: Path | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app_instance: FastAPI):
        settings = load_configuration(env_file)
        repo = repository or SQLiteRepository.from_env(settings)
        runner: TaskRunner | None = None
        app_instance.state.repository = repo
        app_instance.state.model_settings = settings
        try:
            await run_in_threadpool(repo.initialize)
            runner = TaskRunner(repo, settings)
            app_instance.state.task_runner = runner
            runner.start()
            yield
        finally:
            if runner is not None:
                await run_in_threadpool(runner.shutdown)
            await run_in_threadpool(repo.close)

    application = FastAPI(
        title="CareerPilot API",
        version="0.1.0",
        description="Upload job documents and save structured CareerPilot reports.",
        lifespan=lifespan,
    )
    application.add_middleware(UploadSizeLimitMiddleware)
    application.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")

    auth_enabled = repository is None

    @application.middleware("http")
    async def require_local_session(request: Request, call_next):
        path = request.url.path
        public_paths = {
            "/",
            "/login",
            "/register",
            "/forgot-password",
            "/health",
            "/app-config",
            "/auth/status",
        }
        public_auth_posts = {
            ("POST", "/auth/register"),
            ("POST", "/auth/login"),
            ("POST", "/auth/logout"),
        }
        if (
            not auth_enabled
            or path in public_paths
            or path.startswith("/static/")
            or (request.method, path) in public_auth_posts
        ):
            return await call_next(request)

        repo = getattr(request.app.state, "repository", None)
        token = request.cookies.get(SESSION_COOKIE)
        user = (
            repo.get_local_user_for_session(hash_session_token(token))
            if repo is not None and token
            else None
        )
        if user:
            request.state.user = public_user(user)
            return await call_next(request)

        setup_required = repo is None or not repo.has_local_user()
        accepts_html = "text/html" in request.headers.get("accept", "")
        if accepts_html:
            destination = "/register" if setup_required else "/login"
            next_path = path
            if request.url.query:
                next_path += "?" + request.url.query
            return RedirectResponse(
                url=f"{destination}?next={quote(next_path, safe='/')}",
                status_code=303,
            )
        return JSONResponse(
            status_code=401,
            content={
                "detail": "authentication required",
                "code": "setup_required" if setup_required else "authentication_required",
            },
        )

    def get_repo() -> SQLiteRepository:
        return application.state.repository

    def role_catalog_item(role, repo: SQLiteRepository) -> RoleCatalogItem:
        status_data = repo.get_role_profile_status(role.id)
        version = status_data["version"]
        attempt = status_data["attempt"]
        updated_at = None
        warning = None
        reason = None
        if version:
            updated_at = datetime.fromisoformat(version["created_at"])
            if updated_at.tzinfo is None:
                updated_at = updated_at.replace(tzinfo=UTC)
            stale = datetime.now(UTC) - updated_at.astimezone(UTC) > timedelta(days=PROFILE_MAX_AGE_DAYS)
            available = not stale
            sample_count = version["sample_count"]
            unknown_date_count = version["unknown_date_count"]
            company_count = version["company_count"]
            if stale:
                reason = f"上次成功更新于 {updated_at.date().isoformat()}，已超过 {PROFILE_MAX_AGE_DAYS} 天，暂停新分析。"
            if attempt and attempt["status"] != "published" and attempt["attempted_at"] > version["created_at"]:
                warning = attempt["reason"] or "最近一次刷新未发布新版本，当前继续使用上一个有效版本。"
                if not stale:
                    warning = "最近一次刷新未成功；当前继续使用上一个有效版本。" + warning
        else:
            available = False
            sample_count = attempt["sample_count"] if attempt else 0
            unknown_date_count = attempt["unknown_date_count"] if attempt else 0
            company_count = attempt["company_count"] if attempt else 0
            reason = (
                attempt["reason"]
                if attempt and attempt["reason"]
                else "尚无满足来源许可及试运行样本门槛的招聘数据。"
            )
        return RoleCatalogItem(
            id=role.id,
            name=role.name,
            scope="实习",
            sample_count=sample_count,
            unknown_date_count=unknown_date_count,
            company_count=company_count,
            updated_at=updated_at,
            available=available,
            reason=reason,
            warning=warning,
        )

    def decorate_gap_report(repo: SQLiteRepository, record: dict) -> dict:
        role_id = record.get("role_id")
        profile = repo.get_profile_source_evidence(record["job_report_id"])
        if not role_id or profile is None:
            return record
        source_report = repo.get_report(record["job_report_id"], include_analysis=False)
        record["profile_generation_method"] = (
            source_report.get("generation_method") if source_report else None
        )
        record["profile_user_edited"] = bool(source_report and source_report.get("user_edited"))
        role_evidence = repo.get_report_role_evidence(record["job_report_id"])
        gap_items = record.get("analysis", {}).get("items", [])
        candidates = []
        for evidence_item in role_evidence:
            if not evidence_item.get("is_requirement"):
                continue
            matched = next(
                (
                    item for item in gap_items
                    if item.get("requirement_quote") == evidence_item["source_quote"]
                    and item.get("requirement_name") == evidence_item["requirement_name"]
                ),
                None,
            )
            if matched is None:
                matched = next(
                    (item for item in gap_items if item.get("requirement_quote") == evidence_item["source_quote"]),
                    None,
                )
            if matched is None:
                continue
            evidence_sources = [
                item for item in evidence_item["evidence"]
                if item["kind"] != "company_intro"
            ]
            sources = sorted(
                evidence_sources,
                key=lambda item: (not item["included_in_window"], item["company"].casefold()),
            )[:5]
            if evidence_item["mention_job_count"] <= 0 or not sources:
                continue
            resume_evidence = matched.get("evidence_quote") or (
                "当前简历文本未找到直接证据；这不代表本人不会该技能。"
            )
            if matched.get("evidence_quote"):
                location = "相关事实可据实补充在项目经历，并写清本人负责范围；避免添加没有记录支持的量化成果。"
                suggestion = "把已有简历证据与岗位样本中的技能要求对齐，补充项目背景、本人职责和可核验结果。"
            else:
                location = "如确有相关经历，可补充在项目经历或技能栏；没有直接经历时先做可验证练习，再决定是否写入简历。"
                suggestion = "先核对是否有课程、项目或工作事实能支持这项技能；没有证据时用练习产出补足，不要直接声称掌握。"
            source_texts = ", ".join(sorted({item["company"] for item in sources[:3]}))
            sample_basis = (
                f"近 {SAMPLE_WINDOW_DAYS} 天样本中 {evidence_item['mention_job_count']}/"
                f"{evidence_item['sample_count']} 条职位提到该技能，覆盖 "
                f"{evidence_item['company_count']} 家企业（示例：{source_texts}）。"
                "该频率仅反映样本提及情况，不代表录取概率或目标公司的统一要求。"
            )
            candidates.append(
                {
                    "priority": {"missing": 0, "partial": 1, "unknown": 2, "supported": 3}.get(matched["status"], 4),
                    "count": evidence_item["mention_job_count"],
                    "value": RoleSuggestion(
                        requirement_name=matched["requirement_name"],
                        requirement_quote=matched["requirement_quote"],
                        status=matched["status"],
                        sample_count=evidence_item["sample_count"],
                        mention_job_count=evidence_item["mention_job_count"],
                        company_count=evidence_item["company_count"],
                        sample_basis=sample_basis,
                        resume_evidence=resume_evidence,
                        suggested_location=location,
                        suggestion=suggestion,
                        verification="回到项目仓库、课程记录、测试或演示核实职责和结果；无法核验的内容不要写成事实。",
                        sources=[RoleSourceEvidence.model_validate(item) for item in sources],
                    ),
                }
            )
        candidates.sort(key=lambda item: (item["priority"], -item["count"], item["value"].requirement_name))
        record["role_id"] = role_id
        record["profile_version_id"] = profile["profile_version_id"]
        record["profile_updated_at"] = profile["created_at"]
        record["profile_sample_count"] = profile["sample_count"]
        record["profile_company_count"] = profile["company_count"]
        record["role_suggestions"] = [item["value"] for item in candidates[:3]]
        return record

    @application.exception_handler(sqlite3.Error)
    async def storage_error(_: Request, exc: sqlite3.Error) -> JSONResponse:
        return JSONResponse(
            status_code=503, content={"detail": "database unavailable; retry later"}
        )

    @application.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @application.get("/auth/status", include_in_schema=False)
    def auth_status(request: Request) -> dict:
        repo = get_repo()
        token = request.cookies.get(SESSION_COOKIE)
        user = (
            repo.get_local_user_for_session(hash_session_token(token))
            if token
            else None
        )
        return {
            "setup_required": not repo.has_local_user(),
            "authenticated": user is not None,
            "user": public_user(user) if user else None,
        }

    @application.post("/auth/register", include_in_schema=False)
    def register(payload: AuthRegisterRequest, request: Request) -> JSONResponse:
        repo = get_repo()
        username = payload.username.strip()
        email = payload.email.strip().lower()
        if not (2 <= len(username) <= 24) or not username.replace("_", "").isalnum():
            raise HTTPException(
                status_code=422,
                detail="用户名需为 2 至 24 位中文、字母、数字或下划线。",
            )
        if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", email):
            raise HTTPException(status_code=422, detail="请输入有效的邮箱地址。")
        if payload.password != payload.password_confirm:
            raise HTTPException(status_code=422, detail="两次输入的密码不一致。")
        try:
            user = repo.create_local_user(
                username=username,
                email=email,
                password_hash=hash_password(payload.password),
            )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(
                status_code=409,
                detail="用户名或邮箱已被使用。",
            ) from exc
        if user is None:
            raise HTTPException(status_code=500, detail="无法创建本地账号。")
        token = new_session_token()
        repo.create_local_session(
            user_id=user["id"],
            token_hash=hash_session_token(token),
            expires_at=session_expiry(),
        )
        response = JSONResponse({"user": public_user(user)})
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=60 * 60 * 24 * 14,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="lax",
            path="/",
        )
        return response

    @application.post("/auth/login", include_in_schema=False)
    def login(payload: AuthLoginRequest, request: Request) -> JSONResponse:
        user = get_repo().get_local_user(payload.identifier.strip())
        if user is None or not verify_password(payload.password, user["password_hash"]):
            raise HTTPException(status_code=401, detail="账号或密码不正确。")
        token = new_session_token()
        get_repo().create_local_session(
            user_id=user["id"],
            token_hash=hash_session_token(token),
            expires_at=session_expiry(),
        )
        response = JSONResponse({"user": public_user(user)})
        response.set_cookie(
            SESSION_COOKIE,
            token,
            max_age=60 * 60 * 24 * 14,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="lax",
            path="/",
        )
        return response

    @application.post("/auth/logout", include_in_schema=False)
    def logout(request: Request) -> JSONResponse:
        token = request.cookies.get(SESSION_COOKIE)
        if token:
            get_repo().delete_local_session(hash_session_token(token))
        response = JSONResponse({"authenticated": False})
        response.delete_cookie(
            SESSION_COOKIE,
            httponly=True,
            secure=request.url.scheme == "https",
            samesite="lax",
            path="/",
        )
        return response

    @application.get("/app-config", include_in_schema=False)
    def app_config() -> dict[str, bool]:
        return {"allow_live_mode": live_mode_allowed(application.state.model_settings)}

    @application.get("/roles", response_model=list[RoleCatalogItem])
    def list_roles() -> list[RoleCatalogItem]:
        repo = get_repo()
        return [role_catalog_item(role, repo) for role in ROLE_CATALOG]

    @application.get("/", include_in_schema=False)
    def landing_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "landing.html")

    @application.get("/login", include_in_schema=False)
    def login_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "login.html")

    @application.get("/register", include_in_schema=False)
    def register_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "register.html")

    @application.get("/forgot-password", include_in_schema=False)
    def forgot_password_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "forgot-password.html")

    @application.get("/workspace", include_in_schema=False)
    def workspace_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "dashboard.html")

    @application.get("/analyze", include_in_schema=False)
    def analysis_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    @application.get("/documents-view", include_in_schema=False)
    def documents_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "documents.html")

    @application.get("/reports-view", include_in_schema=False)
    def reports_page() -> FileResponse:
        return FileResponse(STATIC_DIR / "reports.html")

    @application.post(
        "/documents",
        response_model=DocumentRecord,
        status_code=status.HTTP_201_CREATED,
    )
    def upload_document(
        file: Annotated[UploadFile, File()],
        kind: Annotated[DocumentKind, Form()],
    ) -> DocumentRecord:
        filename = file.filename or "uploaded-document"
        try:
            data = file.file.read(MAX_DOCUMENT_BYTES + 1)
            parsed = parse_document(filename, data, file.content_type)
            if kind == "job_description":
                validate_job_description(parsed.content)
        except DocumentTooLargeError as exc:
            raise HTTPException(status_code=413, detail=str(exc)) from exc
        except DocumentParseError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ExtractionInputError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        finally:
            file.file.close()

        record = get_repo().add_document(
            kind=kind,
            source_name=parsed.source_name,
            mime_type=parsed.mime_type,
            size_bytes=parsed.size_bytes,
            content=parsed.content,
        )
        return DocumentRecord.model_validate(redact_display_payload(record))

    @application.get("/documents", response_model=list[DocumentRecord])
    def list_documents() -> list[DocumentRecord]:
        return [
            DocumentRecord.model_validate(redact_display_payload(item))
            for item in get_repo().list_documents()
        ]

    @application.get("/documents/{document_id}", response_model=DocumentDetail)
    def get_document(document_id: str) -> DocumentDetail:
        record = get_repo().get_document(document_id, include_content=True)
        if record is None:
            raise HTTPException(status_code=404, detail="document not found")
        return DocumentDetail.model_validate(redact_display_payload(record))

    @application.delete("/documents/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_document(document_id: str) -> None:
        try:
            deleted = get_repo().delete_document_if_unreferenced(document_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="document not found")

    @application.post(
        "/reports",
        response_model=ReportRecord,
        status_code=status.HTTP_201_CREATED,
    )
    def create_report(request: ReportCreateRequest) -> ReportRecord:
        repo = get_repo()
        document = repo.get_document(request.job_document_id, include_content=True)
        if document is None:
            raise HTTPException(status_code=404, detail="job document not found")
        if document["kind"] != "job_description":
            raise HTTPException(status_code=422, detail="document kind must be job_description")
        if request.mode == "live" and not live_mode_allowed(application.state.model_settings):
            raise HTTPException(status_code=403, detail="live model mode is disabled on this deployment")

        try:
            validate_job_description(document["content"])
            if request.mode == "live":
                client = OpenAICompatibleClient.from_env(application.state.model_settings)
                model_name = client.config.model_name
            else:
                client = MockModelClient()
                model_name = None
            analysis = extract_job_requirements(document["content"], client)
        except ExtractionInputError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ModelConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except (ExtractionError, ModelRequestError) as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
        record = repo.add_report(
            job_document_id=request.job_document_id,
            analysis=analysis,
            mode=request.mode,
            model_name=model_name,
        )
        return ReportRecord.model_validate(record)

    @application.get("/reports", response_model=list[ReportRecord])
    def list_reports() -> list[ReportRecord]:
        return [ReportRecord.model_validate(item) for item in get_repo().list_reports()]

    @application.post(
        "/role-reports",
        response_model=ReportDetail,
        status_code=status.HTTP_201_CREATED,
    )
    def create_role_report(request: RoleReportCreateRequest) -> ReportDetail:
        repo = get_repo()
        role = next((item for item in ROLE_CATALOG if item.id == request.role_id), None)
        if role is None:
            raise HTTPException(status_code=422, detail="role_id is not in the preset role catalog")
        if request.mode != "mock":
            raise HTTPException(
                status_code=403,
                detail="岗位画像流程在本地版本中仅支持 Mock 模式，不会调用模型 API。",
            )
        if request.mode == "live" and not live_mode_allowed(application.state.model_settings):
            raise HTTPException(status_code=403, detail="live model mode is disabled on this deployment")
        role_item = role_catalog_item(role, repo)
        if not role_item.available:
            raise HTTPException(
                status_code=409,
                detail=role_item.reason or "该岗位当前没有可用的招聘样本。",
            )
        try:
            report = repo.create_role_report(role_id=role.id, mode=request.mode)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if report is None:
            raise HTTPException(status_code=409, detail="该岗位当前没有已发布的有效画像版本。")
        report["role_evidence"] = repo.get_report_role_evidence(report["id"])
        return ReportDetail.model_validate(redact_display_payload(report))

    @application.get("/reports/{report_id}", response_model=ReportDetail)
    def get_report(report_id: str) -> ReportDetail:
        record = get_repo().get_report(report_id, include_analysis=True)
        if record is None:
            raise HTTPException(status_code=404, detail="report not found")
        record["role_evidence"] = get_repo().get_report_role_evidence(report_id)
        return ReportDetail.model_validate(record)

    @application.put("/reports/{report_id}/requirements", response_model=ReportDetail)
    def update_report_requirements(
        report_id: str,
        requirements: JobRequirements,
    ) -> ReportDetail:
        """Persist the user's confirmation or edits before gap analysis."""

        repo = get_repo()
        report = repo.get_report(report_id, include_analysis=True)
        if report is None:
            raise HTTPException(status_code=404, detail="report not found")
        document = repo.get_document(report["job_document_id"], include_content=True)
        if document is None:
            raise HTTPException(status_code=404, detail="job document not found")
        if report.get("profile_version_id"):
            profile_evidence = [
                item for item in repo.get_report_role_evidence(report_id)
                if item.get("is_requirement")
            ]
            invalid_quotes = []
            for item in requirements.requirements:
                named_matches = [
                    source for source in profile_evidence
                    if source["requirement_name"] == item.name
                ]
                matches = named_matches or [
                    source for source in profile_evidence
                    if source["source_quote"] == item.source_quote
                    or any(evidence["quote"] == item.source_quote for evidence in source["evidence"])
                ]
                if not any(
                    item.source_quote in {source["source_quote"], *(evidence["quote"] for evidence in source["evidence"])}
                    for source in matches
                ):
                    invalid_quotes.append(item.source_quote)
        else:
            invalid_quotes = [
                item.source_quote
                for item in requirements.requirements
                if item.source_quote not in document["content"]
            ]
        if invalid_quotes:
            raise HTTPException(
                status_code=422,
                detail="every requirement source_quote must come from the uploaded job description",
            )
        try:
            updated = repo.update_report_analysis(report_id, requirements)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if updated is None:
            raise HTTPException(status_code=404, detail="report not found")
        detail = repo.get_report(report_id, include_analysis=True)
        detail["role_evidence"] = repo.get_report_role_evidence(report_id)
        return ReportDetail.model_validate(detail)

    @application.post(
        "/gap-reports",
        response_model=GapReportRecord,
        status_code=status.HTTP_201_CREATED,
    )
    def create_gap_report(request: GapReportCreateRequest) -> GapReportRecord:
        repo = get_repo()
        job_report = repo.get_report(request.job_report_id, include_analysis=True)
        if job_report is None:
            raise HTTPException(status_code=404, detail="job report not found")
        resume = repo.get_document(request.resume_document_id, include_content=True)
        if resume is None:
            raise HTTPException(status_code=404, detail="resume document not found")
        if resume["kind"] != "resume":
            raise HTTPException(status_code=422, detail="document kind must be resume")
        if request.mode == "live" and not live_mode_allowed(application.state.model_settings):
            raise HTTPException(status_code=403, detail="live model mode is disabled on this deployment")

        try:
            requirements = JobRequirements.model_validate(job_report["analysis"])
            if request.mode == "live":
                client = OpenAICompatibleClient.from_env(application.state.model_settings)
                model_name = client.config.model_name
            else:
                client = MockModelClient()
                model_name = None
            analysis = analyze_resume_gap(resume["content"], requirements, client)
        except ExtractionInputError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc
        except ModelConfigurationError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        except (GapAnalysisError, ModelRequestError) as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc

        record = repo.add_gap_report(
            job_report_id=request.job_report_id,
            resume_document_id=request.resume_document_id,
            analysis=analysis,
            mode=request.mode,
            model_name=model_name,
        )
        return GapReportRecord.model_validate(redact_display_payload(record))

    @application.get("/gap-reports", response_model=list[GapReportRecord])
    def list_gap_reports() -> list[GapReportRecord]:
        return [
            GapReportRecord.model_validate(redact_display_payload(item))
            for item in get_repo().list_gap_reports()
        ]

    @application.get("/gap-reports/{gap_report_id}", response_model=GapReportDetail)
    def get_gap_report(gap_report_id: str) -> GapReportDetail:
        record = get_repo().get_gap_report(gap_report_id, include_analysis=True)
        if record is None:
            raise HTTPException(status_code=404, detail="gap report not found")
        record = decorate_gap_report(get_repo(), record)
        return GapReportDetail.model_validate(redact_display_payload(record))

    @application.delete("/gap-reports/{gap_report_id}", status_code=status.HTTP_204_NO_CONTENT)
    def delete_gap_report(gap_report_id: str) -> None:
        try:
            deleted = get_repo().delete_gap_report(gap_report_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="gap report not found")

    @application.delete(
        "/gap-reports/{gap_report_id}/data",
        status_code=status.HTTP_204_NO_CONTENT,
    )
    def delete_gap_report_data(gap_report_id: str) -> None:
        try:
            deleted = get_repo().delete_gap_report_and_sources(gap_report_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if not deleted:
            raise HTTPException(status_code=404, detail="gap report not found")

    @application.get(
        "/gap-reports/{gap_report_id}/export",
        response_class=PlainTextResponse,
        include_in_schema=False,
    )
    def export_gap_report(gap_report_id: str) -> PlainTextResponse:
        record = get_repo().get_gap_report(gap_report_id, include_analysis=True)
        if record is None:
            raise HTTPException(status_code=404, detail="gap report not found")
        record = decorate_gap_report(get_repo(), record)
        return PlainTextResponse(
            redact_display_text(render_gap_report_markdown(record)),
            media_type="text/markdown; charset=utf-8",
            headers={
                "Content-Disposition": 'attachment; filename="careerpilot-gap-report.md"'
            },
        )

    @application.post(
        "/tasks",
        response_model=TaskRecord,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def create_task(request: TaskCreateRequest) -> TaskRecord:
        repo = get_repo()
        job = repo.get_document(request.job_document_id, include_content=False)
        resume = repo.get_document(request.resume_document_id, include_content=False)
        if job is None or resume is None:
            raise HTTPException(status_code=404, detail="task input document not found")
        if job["kind"] != "job_description" or resume["kind"] != "resume":
            raise HTTPException(
                status_code=422,
                detail="task inputs must be job_description and resume",
            )
        if request.mode == "live" and not live_mode_allowed(application.state.model_settings):
            raise HTTPException(status_code=403, detail="live model mode is disabled on this deployment")
        if request.job_report_id:
            job_report = repo.get_report(request.job_report_id, include_analysis=False)
            if job_report is None:
                raise HTTPException(status_code=404, detail="job report not found")
            if job_report["job_document_id"] != request.job_document_id:
                raise HTTPException(
                    status_code=422,
                    detail="job report does not belong to the selected job document",
                )
            if job_report.get("profile_version_id") and request.mode != "mock":
                raise HTTPException(
                    status_code=403,
                    detail="基于预设岗位的简历分析仅支持 Mock 模式，不会调用模型 API。",
                )
        task = repo.create_task(
            job_document_id=request.job_document_id,
            resume_document_id=request.resume_document_id,
            mode=request.mode,
            job_report_id=request.job_report_id,
        )
        application.state.task_runner.submit(task["id"])
        return TaskRecord.model_validate(task)

    @application.get("/tasks", response_model=list[TaskRecord])
    def list_tasks(active_only: Annotated[bool, Query()] = False) -> list[TaskRecord]:
        return [
            TaskRecord.model_validate(item)
            for item in get_repo().list_tasks(active_only=active_only)
        ]

    @application.get("/tasks/{task_id}", response_model=TaskRecord)
    def get_task(task_id: str) -> TaskRecord:
        task = get_repo().get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        return TaskRecord.model_validate(task)

    @application.get("/tasks/{task_id}/events", response_model=list[TaskEvent])
    def list_task_events(
        task_id: str,
        after_sequence: Annotated[int, Query(ge=0)] = 0,
    ) -> list[TaskEvent]:
        if get_repo().get_task(task_id) is None:
            raise HTTPException(status_code=404, detail="task not found")
        return [
            TaskEvent.model_validate(item)
            for item in get_repo().list_task_events(task_id, after_sequence=after_sequence)
        ]

    @application.post("/tasks/{task_id}/cancel", response_model=TaskRecord)
    def cancel_task(task_id: str) -> TaskRecord:
        task = get_repo().get_task(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        application.state.task_runner.cancel(task_id)
        updated = get_repo().get_task(task_id)
        return TaskRecord.model_validate(updated)

    @application.post(
        "/tasks/{task_id}/retry",
        response_model=TaskRecord,
        status_code=status.HTTP_202_ACCEPTED,
    )
    def retry_task(task_id: str) -> TaskRecord:
        try:
            task = get_repo().retry_task(task_id)
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        if task is None:
            raise HTTPException(status_code=404, detail="task not found")
        application.state.task_runner.submit(task_id)
        return TaskRecord.model_validate(task)

    return application


app = create_app()
