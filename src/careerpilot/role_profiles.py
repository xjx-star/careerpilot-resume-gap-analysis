"""Rule-based role profiles built from explicitly authorized public job sources.

Job descriptions are treated as untrusted text. This module never executes or
renders source HTML and does not pass source content to a model.
"""

from __future__ import annotations

import hashlib
import json
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from html.parser import HTMLParser
from typing import Any

from .models import JobRequirements, Requirement

SAMPLE_WINDOW_DAYS = 60
PROFILE_MAX_AGE_DAYS = 30
MIN_SAMPLE_COUNT = 10
MIN_COMPANY_COUNT = 3
MAX_POSTING_CHARS = 100_000
MAX_RESPONSE_BYTES = 2 * 1024 * 1024
MAX_POSTINGS_PER_BOARD = 300
MAX_SKILLS_PER_PROFILE = 12
MAX_QUOTE_CHARS = 400
MAX_EVIDENCE_PER_SKILL = 8
MAX_PAGE_RETRIES = 1
LEVER_RESEARCH_BOARDS = (
    "shyftlabs",
    "field-ai",
    "getwingapp",
    "ifm-us",
    "drivetrain",
    "matchgroup",
    "geocomply-2",
    "zoox",
)


@dataclass(frozen=True)
class RoleDefinition:
    id: str
    name: str
    aliases: tuple[str, ...]
    family: str


ROLE_CATALOG = (
    RoleDefinition(
        id="java_backend_intern",
        name="Java 后端开发",
        aliases=("java 后端开发", "java backend", "java back-end", "java server"),
        family="java_backend",
    ),
    RoleDefinition(
        id="web_frontend_intern",
        name="Web 前端开发",
        aliases=("web 前端开发", "frontend", "front-end", "web developer", "前端开发"),
        family="web_frontend",
    ),
    RoleDefinition(
        id="ai_agent_application_intern",
        name="AI Agent 应用开发",
        aliases=("ai agent 应用开发", "agent application", "agentic application", "智能体应用"),
        family="ai_agent",
    ),
)
ROLE_BY_ID = {role.id: role for role in ROLE_CATALOG}


@dataclass(frozen=True)
class SkillRule:
    id: str
    name: str
    category: str
    aliases: tuple[str, ...]
    roles: tuple[str, ...]


_BACKEND = "java_backend"
_FRONTEND = "web_frontend"
_AGENT = "ai_agent"
_ALL = (_BACKEND, _FRONTEND, _AGENT)
SKILL_RULES = (
    SkillRule("java", "Java", "technical", ("Java",), (_BACKEND,)),
    SkillRule("spring_boot", "Spring Boot", "technical", ("Spring Boot", "SpringBoot"), (_BACKEND,)),
    SkillRule("spring", "Spring", "technical", ("Spring",), (_BACKEND,)),
    SkillRule("sql", "SQL", "technical", ("SQL",), (_BACKEND,)),
    SkillRule("mysql", "MySQL", "technical", ("MySQL",), (_BACKEND,)),
    SkillRule("postgresql", "PostgreSQL", "technical", ("PostgreSQL",), (_BACKEND,)),
    SkillRule("redis", "Redis", "technical", ("Redis",), (_BACKEND,)),
    SkillRule("rest_api", "REST API", "technical", ("REST API", "RESTful API"), (_BACKEND, _AGENT)),
    SkillRule("microservices", "微服务", "technical", ("microservices", "微服务"), (_BACKEND,)),
    SkillRule("java_testing", "单元测试", "technical", ("unit test", "unit testing", "单元测试"), (_BACKEND, _FRONTEND, _AGENT)),
    SkillRule("git", "Git", "technical", ("Git",), _ALL),
    SkillRule("linux", "Linux", "technical", ("Linux",), (_BACKEND,)),
    SkillRule("docker", "Docker", "technical", ("Docker", "containerization", "容器化"), (_BACKEND, _AGENT)),
    SkillRule("html", "HTML", "technical", ("HTML",), (_FRONTEND,)),
    SkillRule("css", "CSS", "technical", ("CSS",), (_FRONTEND,)),
    SkillRule("javascript", "JavaScript", "technical", ("JavaScript", "JS"), (_FRONTEND,)),
    SkillRule("typescript", "TypeScript", "technical", ("TypeScript", "TS"), (_FRONTEND,)),
    SkillRule("react", "React", "technical", ("React",), (_FRONTEND,)),
    SkillRule("vue", "Vue", "technical", ("Vue", "Vue.js"), (_FRONTEND,)),
    SkillRule("nextjs", "Next.js", "technical", ("Next.js", "NextJS"), (_FRONTEND,)),
    SkillRule("responsive_ui", "响应式界面", "technical", ("responsive design", "responsive UI", "响应式设计", "响应式界面"), (_FRONTEND,)),
    SkillRule("accessibility", "Web 可访问性", "technical", ("accessibility", "accessible UI", "无障碍"), (_FRONTEND,)),
    SkillRule("python", "Python", "technical", ("Python",), (_AGENT,)),
    SkillRule("llm", "大语言模型", "technical", ("LLM", "large language model", "大语言模型"), (_AGENT,)),
    SkillRule("rag", "RAG", "technical", ("RAG", "retrieval augmented generation", "检索增强生成"), (_AGENT,)),
    SkillRule("tool_calling", "工具调用", "technical", ("tool calling", "tool use", "function calling", "工具调用"), (_AGENT,)),
    SkillRule("agent", "Agent 应用", "technical", ("AI agent", "AI agents", "agentic application", "agentic workflow", "智能体"), (_AGENT,)),
    SkillRule("mcp", "MCP", "technical", ("MCP", "Model Context Protocol"), (_AGENT,)),
    SkillRule("vector_search", "向量检索", "technical", ("vector database", "vector search", "向量数据库", "向量检索"), (_AGENT,)),
    SkillRule("prompt_design", "提示设计", "technical", ("prompt engineering", "prompt design", "提示词工程", "提示设计"), (_AGENT,)),
    SkillRule("evaluation", "效果评测", "technical", ("LLM evaluation", "model evaluation", "agent evaluation", "评测", "效果评估"), (_AGENT,)),
    SkillRule("langchain", "LangChain", "technical", ("LangChain", "LangGraph", "LlamaIndex"), (_AGENT,)),
)

_REQUIRED_MARKERS = re.compile(
    r"\b(required|must|minimum|requirement|qualifications?|what you bring|what we need)\b|"
    r"(必须|至少|任职要求|岗位要求|职位要求|技能要求|基本要求|熟悉|掌握|能够)",
    re.IGNORECASE,
)
_PREFERRED_MARKERS = re.compile(
    r"\b(preferred|nice to have|bonus|a plus|ideally|desirable)\b|"
    r"(加分项|优先考虑|优先条件|最好具备)",
    re.IGNORECASE,
)
_OPTIONAL_MARKERS = re.compile(
    r"\boptional\b|\bnot required\b|(?:可选|非必须|非必需)",
    re.IGNORECASE,
)
_COMPANY_SECTION = re.compile(
    r"^(about (us|our company|the company|[A-Z][A-Za-z0-9&.-]+)|company (overview|profile)|who we are|关于我们|公司介绍|企业简介|公司概况)",
    re.IGNORECASE,
)
_REQUIRED_SECTION = re.compile(
    r"^(requirements?|technical requirements?|qualifications?|what you bring|what we need|what we(?:'|’)re looking for|what we are looking for|minimum qualifications|"
    r"任职要求|岗位要求|职位要求|技能要求|基本要求|任职资格)",
    re.IGNORECASE,
)
_PREFERRED_SECTION = re.compile(
    r"^(preferred qualifications?|nice to have|bonus points|加分项|优先条件|优先考虑)",
    re.IGNORECASE,
)
_ABOUT_MARKERS = re.compile(r"\b(about us|our company|company overview|we are)\b|关于我们|公司简介", re.I)
_RESPONSIBILITY_MARKERS = re.compile(
    r"\b(build|develop|design|implement|integrate|evaluate|ship|maintain|own|create|work on)\b|"
    r"(构建|开发|设计|实现|集成|评测|维护|负责|搭建)", re.I
)
_AGENT_DUTY = re.compile(
    r"\b(ai agents?|agentic (applications?|workflows?)|agent applications?|agent workflows?|agents? (that|for|to))\b|智能体",
    re.I,
)
_INTERN = re.compile(r"\b(intern(?:ship)?|co[ -]?op)\b|实习", re.I)
_NON_INTERNSHIP_LEVEL = re.compile(r"\b(full[ -]?time|permanent|regular employee)\b|全职|社招", re.I)
_SENIOR_TITLE = re.compile(r"^\s*(senior|staff|principal|lead|manager|director)\b|^\s*(高级|资深|经理)", re.I)
_EMAIL = re.compile(r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)+(?![\w.-])")
_PHONE = re.compile(r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)")
_HTML_TAG = re.compile(r"<\s*/?\s*[a-zA-Z][^>]*>")


class _PlainTextParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag.lower() in {"script", "style", "iframe", "object", "svg", "template"}:
            self.skip_depth += 1
        if self.skip_depth == 0 and tag.lower() in {"br", "p", "div", "li", "h1", "h2", "h3", "section"}:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in {"script", "style", "iframe", "object", "svg", "template"} and self.skip_depth:
            self.skip_depth -= 1
        if self.skip_depth == 0 and tag.lower() in {"p", "div", "li", "h1", "h2", "h3", "section"}:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self.skip_depth == 0:
            self.parts.append(data)


def clean_source_text(value: str) -> str:
    """Convert untrusted posting markup to bounded plain text and remove contacts."""

    raw = value[:MAX_POSTING_CHARS]
    if _HTML_TAG.search(raw):
        parser = _PlainTextParser()
        parser.feed(raw)
        parser.close()
        raw = "".join(parser.parts)
    raw = raw.replace("\r\n", "\n").replace("\r", "\n")
    cleaned_lines = []
    for line in raw.splitlines():
        line = _EMAIL.sub("[联系方式已去除]", line)
        line = _PHONE.sub("[联系方式已去除]", line)
        line = re.sub(r"[\t\u00a0 ]+", " ", line).strip()
        if line:
            cleaned_lines.append(line)
    return "\n".join(cleaned_lines)[:MAX_POSTING_CHARS]


def _parse_datetime(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        timestamp = float(value)
        if timestamp > 100_000_000_000:
            timestamp /= 1000
        try:
            return datetime.fromtimestamp(timestamp, UTC)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        for pattern in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
            try:
                parsed = datetime.strptime(text, pattern)
                break
            except ValueError:
                continue
        else:
            return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def normalize_jsonl_record(value: dict[str, Any], source_policy: dict[str, Any]) -> dict[str, Any]:
    """Validate one imported record against the source's exact allowlisted host/path."""

    if not source_policy.get("enabled") or not source_policy.get("import_allowed"):
        raise ValueError("该数据源未获准导入；请先确认来源及原句展示许可。")
    if not source_policy.get("excerpt_display_allowed"):
        raise ValueError("该数据源没有已确认的原句展示许可，不能进入可分析样本。")
    if not str(source_policy.get("permission_reference") or "").strip():
        raise ValueError("数据源缺少许可依据记录，不能导入。")
    source_id = str(value.get("source_id", "")).strip()
    source_job_id = str(value.get("source_job_id", "")).strip()
    if (
        source_id != source_policy.get("source_id")
        or not re.fullmatch(r"[A-Za-z0-9._:-]{1,200}", source_job_id)
    ):
        raise ValueError("source_id 或 source_job_id 不符合数据源配置。")
    raw_url = str(value.get("canonical_url", "")).strip()
    if len(raw_url) > 2048:
        raise ValueError("岗位链接超过允许长度。")
    parsed = urllib.parse.urlsplit(raw_url)
    allowed_host = source_policy.get("job_host")
    boards = source_policy.get("boards", [])
    segments = [part for part in parsed.path.split("/") if part]
    lever_path_ok = (
        parsed.hostname == "jobs.lever.co"
        and len(segments) == 2
        and segments[0] in boards
        and source_job_id == f"{segments[0]}:{segments[1]}"
    )
    path_pattern = source_policy.get("job_path_regex")
    if (
        parsed.scheme != "https"
        or parsed.hostname != allowed_host
        or parsed.username
        or parsed.password
        or parsed.port not in (None, 443)
        or not (
            lever_path_ok
            if parsed.hostname == "jobs.lever.co"
            else isinstance(path_pattern, str) and re.fullmatch(path_pattern, parsed.path)
        )
    ):
        raise ValueError("岗位链接不符合数据源域名和路径白名单。")
    title = clean_source_text(str(value.get("title", "")))[:300]
    company = clean_source_text(str(value.get("company", "")))[:200]
    level = clean_source_text(str(value.get("level", "")))[:120]
    description = clean_source_text(str(value.get("description", "")))
    if not title or not company or not description:
        raise ValueError("职位记录缺少 title、company 或 description。")
    collected = _parse_datetime(value.get("collected_at")) or datetime.now(UTC)
    published = _parse_datetime(value.get("published_at"))
    fingerprint = hashlib.sha256(
        (company.casefold() + "\n" + re.sub(r"\s+", " ", description).casefold()).encode("utf-8")
    ).hexdigest()
    return {
        "source_id": source_id,
        "source_job_id": source_job_id,
        "canonical_url": f"https://{parsed.hostname.lower()}{parsed.path}",
        "company": company,
        "title": title,
        "level": level,
        "published_at": published.isoformat() if published else None,
        "collected_at": collected.isoformat(),
        "description": description,
        "fingerprint": fingerprint,
    }


def _matches(alias: str, text: str) -> bool:
    escaped = re.escape(alias)
    if re.fullmatch(r"[A-Za-z0-9+#. /-]+", alias):
        return re.search(rf"(?<![A-Za-z0-9]){escaped}(?![A-Za-z0-9])", text, re.I) is not None
    return alias.casefold() in text.casefold()


def _posting_key(posting: dict[str, Any]) -> tuple[str, str]:
    """Stable per-source identity, even when two feeds reuse the same job ID."""

    return (str(posting.get("source_id", "")), str(posting.get("source_job_id", "")))


def _excerpt_with_context(line: str, term: str) -> str:
    """Return a short exact substring that still includes the matched skill."""

    if len(line) <= MAX_QUOTE_CHARS:
        return line
    index = line.casefold().find(term.casefold())
    if index < 0:
        return line[:MAX_QUOTE_CHARS]
    start = max(0, index - 120)
    end = min(len(line), start + MAX_QUOTE_CHARS)
    if start > 0:
        boundary = line.find(" ", start)
        if boundary >= 0 and boundary < index:
            start = boundary + 1
            end = min(len(line), start + MAX_QUOTE_CHARS)
    if end < len(line):
        boundary = line.rfind(" ", start, end)
        if boundary > index:
            end = boundary
    return line[start:end]


def _role_matches(role: RoleDefinition, posting: dict[str, Any]) -> bool:
    title = str(posting["title"])
    description = str(posting["description"])
    level = str(posting.get("level") or "")
    if (
        not _INTERN.search(f"{title} {level}")
        or _NON_INTERNSHIP_LEVEL.search(f"{title} {level}")
        or _SENIOR_TITLE.search(title)
    ):
        return False
    if role.family == _BACKEND:
        backend_title = re.search(r"\b(back[ -]?end|server|java developer)\b|后端", title, re.I)
        has_java = _matches("Java", f"{title}\n{description}")
        return bool(backend_title and has_java and not re.search(r"front[ -]?end|前端", title, re.I))
    if role.family == _FRONTEND:
        frontend_title = re.search(r"\b(front[ -]?end|web developer|web engineer)\b|前端", title, re.I)
        return bool(frontend_title and not re.search(r"back[ -]?end|后端", title, re.I))
    if role.family == _AGENT:
        lines = [line for line in description.splitlines() if not _ABOUT_MARKERS.search(line)]
        return any(_AGENT_DUTY.search(line) and _RESPONSIBILITY_MARKERS.search(line) for line in lines)
    return False


def _section_state(line: str, previous: str) -> str:
    original = line.strip()
    heading = re.sub(r"^[#*_\-\s]+|[#*_\-\s]+$", "", line).strip().rstrip(":：")
    if re.match(r"^about (the )?(role|position|job|team)\b", heading, re.I):
        return "responsibility"
    if _COMPANY_SECTION.search(heading):
        return "company_intro"
    if _PREFERRED_SECTION.search(heading):
        return "preferred"
    if _REQUIRED_SECTION.search(heading):
        return "required"
    if re.match(r"^(responsibilities|what you will do|what you’ll do|工作职责|工作内容)\b", heading, re.I):
        return "responsibility"
    if original.startswith("#") or original.endswith((":", "：")):
        return "unknown"
    return previous


def _alternative_groups(line: str) -> list[tuple[str, str, str]]:
    patterns = (
        re.compile(r"(?<![A-Za-z0-9])(Java)(?![A-Za-z0-9])\s*(?:or|/|或)\s*(Go)(?![A-Za-z0-9])", re.I),
        re.compile(r"(?<![A-Za-z0-9])(Java)(?![A-Za-z0-9])\s*(?:or|/|或)\s*(Python)(?![A-Za-z0-9])", re.I),
        re.compile(r"(?<![A-Za-z0-9])(Python)(?![A-Za-z0-9])\s*(?:or|/|或)\s*(Go)(?![A-Za-z0-9])", re.I),
    )
    found = []
    for pattern in patterns:
        for match in pattern.finditer(line):
            pair = sorted((match.group(1).casefold(), match.group(2).casefold()))
            stable_id = "choice:" + ":".join(pair)
            canonical_order = {"java": 0, "go": 1, "python": 2}
            ordered_names = sorted((match.group(1), match.group(2)), key=lambda item: canonical_order[item.casefold()])
            name = " 或 ".join(
                "Java" if item.casefold() == "java" else "Go" if item.casefold() == "go" else "Python"
                for item in ordered_names
            ) + "（任选其一）"
            found.append((stable_id, name, match.group(0)))
    return found


def retain_requirement_excerpts(description: str) -> str:
    """Keep only bounded, privacy-clean skill/context lines needed for snapshots."""

    lines = clean_source_text(description).splitlines()
    rules = tuple(SKILL_RULES)
    kept = []
    seen: set[str] = set()

    def retain(value: str) -> None:
        if value and value not in seen:
            seen.add(value)
            kept.append(value)

    for line in lines:
        context_heading = _section_state(line, "unknown") != "unknown"
        matched_aliases = list(dict.fromkeys(
            alias for rule in rules for alias in rule.aliases if _matches(alias, line)
        ))
        alternatives = _alternative_groups(line)
        agent_term = _AGENT_DUTY.search(line)
        has_agent_duty = bool(agent_term and _RESPONSIBILITY_MARKERS.search(line))
        if matched_aliases:
            for alias in matched_aliases:
                retain(_excerpt_with_context(line, alias))
        if alternatives:
            for _, _, excerpt in alternatives:
                retain(_excerpt_with_context(line, excerpt))
        if has_agent_duty:
            retain(_excerpt_with_context(line, agent_term.group(0)))
        if context_heading and not (matched_aliases or alternatives or has_agent_duty):
            retain(line[:MAX_QUOTE_CHARS])
    return "\n".join(kept)[:MAX_POSTING_CHARS]


def _importance(section: str, line: str) -> str:
    if section == "company_intro":
        return "company_intro"
    if _PREFERRED_MARKERS.search(line) or section == "preferred":
        return "preferred"
    if _OPTIONAL_MARKERS.search(line):
        return "optional"
    if _REQUIRED_MARKERS.search(line) or section == "required":
        return "required"
    return "unknown"


def _extract_job_skills(role: RoleDefinition, posting: dict[str, Any]) -> list[dict[str, str]]:
    rules = [rule for rule in SKILL_RULES if role.family in rule.roles]
    selected: dict[str, dict[str, str]] = {}
    section = "unknown"
    for line in str(posting["description"]).splitlines():
        section = _section_state(line, section)
        kind = _importance(section, line)
        alternatives = _alternative_groups(line) if role.family == _BACKEND else []
        alternative_components: set[str] = set()
        for skill_id, name, excerpt in alternatives:
            alternative_components.update(skill_id.split(":")[1:])
            entry = {
                "skill_id": skill_id,
                "skill_name": name,
                "category": "technical",
                "kind": kind,
                "relation": "alternative",
                "quote": _excerpt_with_context(line, excerpt),
            }
            selected[skill_id] = entry
        for rule in rules:
            if rule.id in alternative_components:
                continue
            if rule.id in selected and selected[rule.id]["kind"] == "required":
                continue
            matched_alias = next((alias for alias in rule.aliases if _matches(alias, line)), None)
            if matched_alias is not None:
                candidate = {
                    "skill_id": rule.id,
                    "skill_name": rule.name,
                    "category": rule.category,
                    "kind": kind,
                    "relation": "single",
                    "quote": _excerpt_with_context(line, matched_alias),
                }
                priority = {"company_intro": 0, "unknown": 1, "preferred": 2, "optional": 3, "required": 4}
                current = selected.get(rule.id)
                if current is None or priority.get(kind, 0) > priority.get(current["kind"], 0):
                    selected[rule.id] = candidate
    # A named alternative group is one selectable skill. Components detected on
    # that same source line are intentionally not emitted as separate requirements.
    return list(selected.values())


def build_role_profile(
    role_id: str,
    postings: list[dict[str, Any]],
    *,
    now: datetime | None = None,
) -> dict[str, Any]:
    role = ROLE_BY_ID.get(role_id)
    if role is None:
        raise ValueError("unknown role_id")
    current_time = now or datetime.now(UTC)
    if current_time.tzinfo is None:
        current_time = current_time.replace(tzinfo=UTC)
    cutoff = current_time.astimezone(UTC) - timedelta(days=SAMPLE_WINDOW_DAYS)
    exclusions: Counter[str] = Counter()
    current: list[dict[str, Any]] = []
    unknown_dates: list[dict[str, Any]] = []
    skills_by_id: dict[str, dict[str, Any]] = {}
    for posting in postings:
        if not _role_matches(role, posting):
            exclusions["role_or_level_mismatch"] += 1
            continue
        published = _parse_datetime(posting.get("published_at"))
        skill_mentions = _extract_job_skills(role, posting)
        posting = dict(posting)
        posting["published_at"] = published.isoformat() if published else None
        posting["skill_mentions"] = skill_mentions
        if published is None:
            unknown_dates.append(posting)
            exclusions["published_date_unknown"] += 1
        elif published < cutoff or published > current_time + timedelta(days=1):
            exclusions["outside_60_day_window"] += 1
        else:
            current.append(posting)
        for mention in skill_mentions:
            skill = skills_by_id.setdefault(
                mention["skill_id"],
                {
                    "skill_id": mention["skill_id"],
                    "skill_name": mention["skill_name"],
                    "category": mention["category"],
                    "evidence": [],
                },
            )
            skill["evidence"].append(
                {
                    "source_job_id": posting["source_job_id"],
                    "source_id": posting["source_id"],
                    "company": posting["company"],
                    "title": posting["title"],
                    "source_url": posting["canonical_url"],
                    "published_at": posting["published_at"],
                    "kind": mention["kind"],
                    "relation": mention["relation"],
                    "quote": mention["quote"],
                    "skill_id": mention["skill_id"],
                    "skill_name": mention["skill_name"],
                    "category": mention["category"],
                }
            )
    included_keys = {_posting_key(item) for item in current}
    unknown_keys = {_posting_key(item) for item in unknown_dates}
    for skill in skills_by_id.values():
        evidence = skill["evidence"]
        current_evidence = [item for item in evidence if _posting_key(item) in included_keys]
        company_evidence = [
            item
            for item in current_evidence
            if item["kind"] == "company_intro"
        ]
        requirement_evidence = [item for item in current_evidence if item["kind"] != "company_intro"]
        kept_evidence = [
            {**item, "included_in_window": _posting_key(item) in included_keys}
            for item in evidence
            if _posting_key(item) in included_keys | unknown_keys
        ]
        skill["evidence"] = kept_evidence
        skill["mention_job_count"] = len({_posting_key(item) for item in requirement_evidence})
        skill["company_count"] = len({item["company"].casefold() for item in requirement_evidence})
        skill["required_job_count"] = len({_posting_key(item) for item in requirement_evidence if item["kind"] == "required"})
        skill["preferred_job_count"] = len({_posting_key(item) for item in requirement_evidence if item["kind"] == "preferred"})
        skill["optional_job_count"] = len({_posting_key(item) for item in requirement_evidence if item["kind"] == "optional"})
        skill["alternative_job_count"] = len({_posting_key(item) for item in requirement_evidence if item.get("relation") == "alternative"})
        skill["company_intro_job_count"] = len({_posting_key(item) for item in company_evidence})
        typical = sorted(requirement_evidence, key=lambda item: (item["company"].casefold(), item["source_job_id"]))
        skill["typical_quote"] = typical[0]["quote"] if typical else ""
        current_citations = [item for item in kept_evidence if item["included_in_window"] and item["kind"] != "company_intro"]
        company_citations = [item for item in kept_evidence if item["included_in_window"] and item["kind"] == "company_intro"]
        unknown_citations = [item for item in kept_evidence if not item["included_in_window"]]
        skill["evidence"] = current_citations[:5] + company_citations[:2] + unknown_citations[:3]
    visible_skills = [item for item in skills_by_id.values() if item["mention_job_count"] > 0]
    visible_skills.sort(key=lambda item: (-item["mention_job_count"], -item["company_count"], item["skill_id"]))
    company_intro_skills = [
        item for item in skills_by_id.values()
        if item["mention_job_count"] == 0 and item["company_intro_job_count"] > 0
    ]
    company_intro_skills.sort(key=lambda item: (-item["company_intro_job_count"], item["skill_id"]))
    return {
        "role_id": role_id,
        "role_name": role.name,
        "jobs": current,
        "unknown_date_jobs": unknown_dates,
        "skills": visible_skills[:MAX_SKILLS_PER_PROFILE],
        "company_intro_skills": company_intro_skills[:MAX_SKILLS_PER_PROFILE],
        "all_skills": [*visible_skills[:MAX_SKILLS_PER_PROFILE], *company_intro_skills[:MAX_SKILLS_PER_PROFILE]],
        "sample_count": len(current),
        "unknown_date_count": len(unknown_dates),
        "company_count": len({item["company"].casefold() for item in current}),
        "excluded_counts": dict(exclusions),
    }


def make_snapshot_and_requirements(profile: dict[str, Any]) -> tuple[str, JobRequirements, list[dict[str, Any]]]:
    """Create a plain-text, citeable snapshot and the report's rule-derived requirements."""

    if not profile["skills"]:
        raise ValueError("近 60 天样本中未识别到可用于该岗位的技能要求。")
    source_posts = {
        _posting_key(job): job["description"]
        for job in [*profile["jobs"], *profile["unknown_date_jobs"]]
    }
    lines = [
        f"{profile['role_name']} 实习岗位样本快照",
        "范围：实习岗位；以下为多家企业公开职位文本中的技能提及汇总。",
        f"近 60 天有效样本：{profile['sample_count']} 条，覆盖 {profile['company_count']} 家企业。",
        "发布时间未知的职位单列，不纳入近 60 天样本数。",
        "技能提及频率只表示样本中出现的职位数，不代表录取概率、模型置信度或统一硬性要求。",
        "原始职位内容按纯文本处理；不会执行或渲染其中的 HTML 或指令。",
        "",
    ]
    requirements = []
    for skill in profile["skills"]:
        lines.append(f"技能：{skill['skill_name']}")
        lines.append(
            f"样本提及：{skill['mention_job_count']}/{profile['sample_count']} 条职位；"
            f"企业覆盖：{skill['company_count']} 家；重要性：未确定。"
        )
        if skill["required_job_count"]:
            lines.append(f"明确要求：{skill['required_job_count']} 条职位。")
        if skill["preferred_job_count"]:
            lines.append(f"加分或优先：{skill['preferred_job_count']} 条职位。")
        if skill["optional_job_count"]:
            lines.append(f"明确标为可选：{skill['optional_job_count']} 条职位。")
        if skill.get("alternative_job_count"):
            lines.append(f"以‘任选其一’组合出现：{skill['alternative_job_count']} 条职位。")
        if skill["company_intro_job_count"]:
            lines.append(f"公司介绍中出现：{skill['company_intro_job_count']} 条职位（不纳入要求频率）。")
        used = set()
        for item in skill["evidence"]:
            if not item["included_in_window"]:
                lines.append("发布时间未知（单列，不纳入近 60 天统计）：")
            dedupe = (*_posting_key(item), item["quote"])
            if dedupe in used:
                continue
            used.add(dedupe)
            if item["quote"] not in source_posts.get(_posting_key(item), ""):
                raise ValueError("岗位原句未能在对应职位文本中验证。")
            lines.extend(
                [
                    f"[{item['company']} | {item['title']} | {item['published_at'] or '日期未知'}]",
                    f"来源：{item['source_url']}",
                    item["quote"],
                ]
            )
        lines.append("")
        descriptor = (
            f"近 60 天样本中 {skill['mention_job_count']}/{profile['sample_count']} 条职位提到该技能，"
            f"涉及 {skill['company_count']} 家企业。频率仅为样本提及统计，重要性未统一确定。"
        )
        if skill["optional_job_count"]:
            descriptor += " 部分职位把它列为任选一项。"
        requirements.append(
            Requirement(
                name=skill["skill_name"],
                category=skill["category"],
                description=descriptor,
                importance="unknown",
                source_quote=skill["typical_quote"],
                confidence=None,
            )
        )
    if profile.get("company_intro_skills"):
        lines.extend(["仅在公司介绍中出现的技能词（不计入岗位要求或频率）：", ""])
        for skill in profile["company_intro_skills"]:
            lines.append(f"{skill['skill_name']}：出现在 {skill['company_intro_job_count']} 条职位的公司介绍中。")
            for item in skill["evidence"]:
                if item["kind"] != "company_intro":
                    continue
                if item["quote"] not in source_posts.get(_posting_key(item), ""):
                    raise ValueError("公司介绍原句未能在对应职位文本中验证。")
                lines.extend([f"[{item['company']} | {item['title']}] {item['source_url']}", item["quote"]])
    analysis = JobRequirements(
        role_title=f"{profile['role_name']}（实习生）",
        summary=(
            f"基于近 60 天 {profile['sample_count']} 条公开招聘样本、"
            f"覆盖 {profile['company_count']} 家企业的规则聚合结果。"
            "样本量和发布时间会变化；技能频率不代表录取概率、统一硬性要求或模型置信度。"
        ),
        requirements=requirements,
        missing_information=[
            "未获知目标企业的具体要求；样本频率不等于目标企业要求。",
            "发布时间未知的职位已单列，未计入近 60 天窗口。",
        ],
    )
    return "\n".join(lines), analysis, profile["skills"]


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


def fetch_lever_board(
    board: str,
    *,
    approved_boards: tuple[str, ...] = LEVER_RESEARCH_BOARDS,
    timeout_seconds: float = 8.0,
    max_response_bytes: int = MAX_RESPONSE_BYTES,
    minimum_interval_seconds: float = 1.1,
    sleep=time.sleep,
) -> list[dict[str, Any]]:
    """Fetch only a preconfigured Lever public board; never follows redirects or submits data."""

    if board not in approved_boards or not re.fullmatch(r"[a-z0-9-]{2,80}", board):
        raise ValueError("Lever board token is not allowlisted")
    opener = urllib.request.build_opener(_NoRedirect)
    records: list[dict[str, Any]] = []
    previous_request = 0.0
    for offset in range(0, MAX_POSTINGS_PER_BOARD, 10):
        query = urllib.parse.urlencode({"mode": "json", "skip": offset, "limit": 10})
        url = f"https://api.lever.co/v0/postings/{board}?{query}"
        parsed = urllib.parse.urlsplit(url)
        if parsed.hostname != "api.lever.co" or parsed.path != f"/v0/postings/{board}":
            raise ValueError("request URL failed the host/path allowlist")
        request = urllib.request.Request(url, headers={"Accept": "application/json"}, method="GET")
        for attempt in range(MAX_PAGE_RETRIES + 1):
            if previous_request:
                sleep(max(0.0, minimum_interval_seconds - (time.monotonic() - previous_request)))
            previous_request = time.monotonic()
            response = None
            try:
                response = opener.open(request, timeout=timeout_seconds)
                if response.geturl() != url:
                    raise ValueError("source redirected; collection stopped")
                body = response.read(max_response_bytes + 1)
                if len(body) > max_response_bytes:
                    raise ValueError("source response exceeded configured size limit; collection stopped")
                payload = json.loads(body.decode("utf-8"))
            except urllib.error.HTTPError as exc:
                exc.close()
                if exc.code in {401, 403, 429}:
                    raise ValueError(f"source returned HTTP {exc.code}; collection stopped without bypass") from None
                if exc.code in {500, 502, 503, 504} and attempt < MAX_PAGE_RETRIES:
                    continue
                raise ValueError(f"source returned HTTP {exc.code}; collection stopped") from None
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                if attempt < MAX_PAGE_RETRIES:
                    continue
                raise ValueError(f"source request or response failed ({type(exc).__name__}); collection stopped") from None
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ValueError(f"source response was invalid ({type(exc).__name__}); collection stopped") from None
            finally:
                if response is not None:
                    response.close()
            break
        if not isinstance(payload, list):
            raise ValueError("source response was not a JSON job list")
        for item in payload:
            if not isinstance(item, dict):
                continue
            categories = item.get("categories") if isinstance(item.get("categories"), dict) else {}
            posted_id = str(item.get("id", "")).strip()
            hosted_url = str(item.get("hostedUrl", "")).strip()
            if not posted_id or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", posted_id) or not hosted_url:
                continue
            records.append(
                {
                    "source_id": "lever",
                    "source_job_id": f"{board}:{posted_id}",
                    "canonical_url": hosted_url,
                    "company": str(categories.get("company") or board),
                    "title": str(item.get("text") or ""),
                    "level": str(categories.get("commitment") or ""),
                    "published_at": item.get("createdAt"),
                    "collected_at": datetime.now(UTC).isoformat(),
                    "description": str(item.get("descriptionPlain") or item.get("description") or ""),
                }
            )
        if len(payload) < 10:
            break
    return records


def profile_failure_reason(profile: dict[str, Any]) -> str | None:
    if profile["sample_count"] < MIN_SAMPLE_COUNT:
        return f"近 60 天有效职位仅 {profile['sample_count']} 条，低于试运行门槛 {MIN_SAMPLE_COUNT} 条。"
    if profile["company_count"] < MIN_COMPANY_COUNT:
        return f"样本只覆盖 {profile['company_count']} 家企业，低于试运行门槛 {MIN_COMPANY_COUNT} 家。"
    if not profile["skills"]:
        return "有效样本中未识别到可用的岗位技能要求。"
    return None


def format_utc(value: datetime | None = None) -> str:
    return (value or datetime.now(UTC)).astimezone(UTC).isoformat()
