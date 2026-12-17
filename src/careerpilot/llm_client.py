"""Small model client abstraction used by the extraction workflow.

The live client intentionally targets an OpenAI-compatible chat-completions
endpoint through the Python standard library. This keeps the first week
focused on the data contract instead of binding the project to one vendor SDK.
"""

from __future__ import annotations

import json
import math
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Protocol


class ModelClient(Protocol):
    def complete(self, system_prompt: str, user_prompt: str) -> str:
        """Return the model's raw text response."""


class ModelConfigurationError(RuntimeError):
    """Raised when live model configuration is incomplete."""


class ModelRequestError(RuntimeError):
    """Raised when a live model request fails or is malformed."""


@dataclass(frozen=True)
class LiveModelConfig:
    api_key: str = field(repr=False)
    model_name: str
    endpoint: str
    timeout_seconds: float = 60.0

    @classmethod
    def from_env(cls, settings: Mapping[str, str] | None = None) -> LiveModelConfig:
        config = os.environ if settings is None else settings
        api_key = (
            config.get("MODEL_API_KEY", "").strip() or config.get("OPENAI_API_KEY", "").strip()
        )
        model_name = config.get("MODEL_NAME", "").strip() or config.get("OPENAI_MODEL", "").strip()
        explicit_endpoint = config.get("MODEL_CHAT_COMPLETIONS_URL", "").strip()
        base_url = config.get("MODEL_BASE_URL", "").strip() or "https://api.openai.com/v1"
        endpoint = explicit_endpoint or f"{base_url.rstrip('/')}/chat/completions"

        missing = [
            name
            for name, value in (
                ("MODEL_API_KEY", api_key),
                ("MODEL_NAME", model_name),
            )
            if not value
        ]
        if missing:
            raise ModelConfigurationError(
                "live model configuration is incomplete: " + ", ".join(missing)
            )

        try:
            parsed = urllib.parse.urlsplit(endpoint)
            valid_url = (
                parsed.scheme in {"https", "http"}
                and parsed.hostname
                and not parsed.username
                and not parsed.password
                and not parsed.query
                and not parsed.fragment
                and not any(character.isspace() for character in endpoint)
            )
            _ = parsed.port  # Force validation of malformed ports.
        except ValueError:
            valid_url = False
        if not valid_url:
            raise ModelConfigurationError(
                "model endpoint must be a valid HTTP(S) URL without credentials"
            )

        raw_timeout = config.get("MODEL_TIMEOUT_SECONDS", "60")
        try:
            timeout_seconds = float(raw_timeout)
        except ValueError as exc:
            raise ModelConfigurationError("MODEL_TIMEOUT_SECONDS must be a number") from exc

        if not math.isfinite(timeout_seconds) or timeout_seconds <= 0:
            raise ModelConfigurationError(
                "MODEL_TIMEOUT_SECONDS must be finite and greater than zero"
            )

        return cls(
            api_key=api_key,
            model_name=model_name,
            endpoint=endpoint,
            timeout_seconds=timeout_seconds,
        )


class OpenAICompatibleClient:
    """Minimal JSON-only client for an OpenAI-compatible endpoint."""

    def __init__(self, config: LiveModelConfig) -> None:
        self.config = config

    @classmethod
    def from_env(cls, settings: Mapping[str, str] | None = None) -> OpenAICompatibleClient:
        return cls(LiveModelConfig.from_env(settings))

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        payload = {
            "model": self.config.model_name,
            "temperature": 0,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_prompt},
            ],
        }
        request = urllib.request.Request(
            self.config.endpoint,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.config.api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_seconds) as response:
                raw_body = response.read().decode("utf-8")
        except urllib.error.HTTPError as exc:
            exc.close()
            # Provider bodies can echo a key or prompt. Expose only safe status guidance.
            hints = {
                401: "check the API key",
                402: "check the provider balance",
                403: "check model permissions",
                429: "rate limit reached; retry later",
            }
            hint = hints.get(exc.code, "check provider availability and model settings")
            raise ModelRequestError(f"model returned HTTP {exc.code}: {hint}") from None
        except TimeoutError as exc:
            raise ModelRequestError("model request timed out") from exc
        except (urllib.error.URLError, OSError) as exc:
            raise ModelRequestError("model request failed; check network and endpoint") from exc
        except UnicodeDecodeError as exc:
            raise ModelRequestError("model response was not UTF-8 text") from exc

        try:
            body = json.loads(raw_body)
            choice = body["choices"][0]
            content = choice["message"]["content"]
        except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
            raise ModelRequestError(
                "model response did not contain choices[0].message.content"
            ) from exc

        if choice.get("finish_reason") not in {None, "stop"}:
            raise ModelRequestError("model response was incomplete or refused; no report was saved")
        if isinstance(content, list):
            text_parts = [
                part["text"]
                for part in content
                if isinstance(part, dict) and isinstance(part.get("text"), str)
            ]
            content = "".join(text_parts)
        if not isinstance(content, str) or not content.strip():
            raise ModelRequestError("model response content was empty or not text")
        return content


class MockModelClient:
    """Deterministic client for tests and local contract demonstrations.

    This is not an AI-quality benchmark. It only proves that the surrounding
    application can enforce and validate the structured-output contract.
    """

    _KNOWN_REQUIREMENTS = (
        ("Python", "technical", "使用 Python 开发服务或脚本", "must_have"),
        ("FastAPI", "technical", "使用 FastAPI 等后端框架", "preferred"),
        ("Java", "technical", "使用 Java 开发服务", "must_have"),
        ("Go", "technical", "使用 Go 开发服务", "must_have"),
        ("HTTP", "technical", "了解 HTTP 协议", "must_have"),
        ("REST API", "technical", "了解或开发 REST API", "must_have"),
        ("关系型数据库", "technical", "了解关系型数据库", "must_have"),
        ("SQLite", "technical", "使用 SQLite 等数据库", "preferred"),
        ("Git", "technical", "能够使用 Git 协作", "must_have"),
        ("Linux", "technical", "了解 Linux 和基础部署", "preferred"),
        ("单元测试", "technical", "能够编写单元测试", "must_have"),
        ("RAG", "technical", "了解 RAG 检索增强生成", "preferred"),
        ("Agent", "technical", "了解 Agent 应用开发", "preferred"),
        ("JSON", "technical", "能够处理 JSON 数据", "preferred"),
    )

    @staticmethod
    def _has_positive_evidence(line: str, terms: list[str], negative_markers: tuple[str, ...]) -> bool:
        for segment in re.split(r"[。；;,.，]", line):
            lowered_segment = segment.casefold()
            for term in terms:
                term_index = lowered_segment.find(term.casefold())
                if term_index >= 0 and not any(
                    marker in segment[:term_index] for marker in negative_markers
                ):
                    return True
        return False

    def complete(self, system_prompt: str, user_prompt: str) -> str:
        del system_prompt
        if "<job_requirements>\n" in user_prompt and "<resume>\n" in user_prompt:
            return self._complete_gap_analysis(user_prompt)
        start_marker = "<job_description>\n"
        end_marker = "\n</job_description>"
        start = user_prompt.find(start_marker)
        end = user_prompt.rfind(end_marker)
        job_text = (
            user_prompt[start + len(start_marker) : end]
            if start >= 0 and end > start
            else user_prompt
        )
        lines = [line.strip() for line in job_text.splitlines() if line.strip()]
        title = next(
            (line.lstrip("# ").strip() for line in lines if line.startswith("#")), "未命名岗位"
        )

        requirements = []
        lowered = job_text.casefold()
        for name, category, description, importance in self._KNOWN_REQUIREMENTS:
            if name.casefold() in lowered:
                source_quote = next(
                    (line for line in lines if name.casefold() in line.casefold()), name
                )
                if "至少一种" in source_quote and name in {"Python", "Java", "Go"}:
                    continue
                requirements.append(
                    {
                        "name": name,
                        "category": category,
                        "description": description,
                        "importance": importance,
                        "source_quote": source_quote,
                        "confidence": 0.99,
                    }
                )

        alternative_language_quote = next(
            (
                line
                for line in lines
                if "至少一种" in line and any(item in line for item in ("Python", "Java", "Go"))
            ),
            None,
        )
        if alternative_language_quote:
            requirements.insert(
                0,
                {
                    "name": "Python、Java 或 Go（至少一种）",
                    "category": "technical",
                    "description": "掌握 Python、Java 或 Go 中至少一种语言",
                    "importance": "must_have",
                    "source_quote": alternative_language_quote,
                    "confidence": 0.99,
                },
            )

        if not requirements:
            source_quote = lines[0] if lines else "岗位描述未提供明确内容"
            requirements.append(
                {
                    "name": "待人工确认的岗位要求",
                    "category": "other",
                    "description": "当前文本中没有识别出明确的标准技能关键词",
                    "importance": "unknown",
                    "source_quote": source_quote,
                    "confidence": 0.4,
                }
            )

        result = {
            "role_title": title,
            "summary": f"样例模式从“{title}”中提取了 {len(requirements)} 项待核对要求。",
            "requirements": requirements,
            "missing_information": ["岗位级别、薪资和具体技术栈深度未在当前抽取中判断"],
        }
        return json.dumps(result, ensure_ascii=False)

    def _complete_gap_analysis(self, user_prompt: str) -> str:
        requirements_start = user_prompt.find("<job_requirements>\n") + len("<job_requirements>\n")
        requirements_end = user_prompt.find("\n</job_requirements>", requirements_start)
        resume_start = user_prompt.find("<resume>\n") + len("<resume>\n")
        resume_end = user_prompt.rfind("\n</resume>")
        requirements = json.loads(user_prompt[requirements_start:requirements_end])
        resume = user_prompt[resume_start:resume_end]
        lines = [line.strip() for line in resume.splitlines() if line.strip()]
        negative_markers = ("尚未", "没有", "暂无", "未曾", "未有", "缺少", "不足", "不熟悉", "未做过")
        known_terms = (
            "Python", "FastAPI", "SQLite", "Git", "HTTP", "REST API", "关系型数据库",
            "Java", "Go", "Linux", "单元测试", "RAG", "Agent", "JSON",
        )

        items = []
        for requirement in requirements["requirements"]:
            name = requirement["name"]
            terms = [term for term in known_terms if term.casefold() in name.casefold()]
            if not terms:
                terms = [term for term in known_terms if term.casefold() in requirement["description"].casefold()]
            terms = terms or [name]
            evidence = next(
                (
                    line
                    for line in lines
                    if self._has_positive_evidence(line, terms, negative_markers)
                ),
                None,
            )
            if evidence is not None and requirement["importance"] == "preferred":
                gap_status = "partial"
            elif evidence is not None:
                gap_status = "supported"
            elif requirement["importance"] == "unknown":
                gap_status = "unknown"
            else:
                gap_status = "missing"
            items.append(
                {
                    "requirement_name": name,
                    "category": requirement["category"],
                    "importance": requirement["importance"],
                    "status": gap_status,
                    "requirement_quote": requirement["source_quote"],
                    "evidence_quote": evidence,
                    "assessment": (
                        f"简历中找到相关证据：{evidence}"
                        if evidence is not None
                        else "当前简历没有找到直接证据"
                    ),
                    "next_action": (
                        "在项目经历中补充结果、规模和个人负责范围"
                        if evidence is not None
                        else f"完成一个可展示的练习，并在简历中补充 {name} 的直接证据"
                    ),
                }
            )
        gaps = [item for item in items if item["status"] != "supported"]
        focus_items = gaps or items
        focus_names = [item["requirement_name"] for item in focus_items]
        plan = [
            {
                "week": 1,
                "title": "确认目标与补强顺序",
                "goal": "把岗位要求拆成可执行的学习和项目目标",
                "steps": ["核对岗位要求和当前证据", "为最高优先级差距设定完成标准"],
                "deliverable": "一页能力差距清单和项目任务看板",
                "acceptance_criteria": "每个重点差距都有明确目标、截止时间和验收方式",
                "related_gap_names": focus_names[:3],
            },
            {
                "week": 2,
                "title": "完成最小练习",
                "goal": "用一个小型可运行练习验证核心技术能力",
                "steps": ["实现最小功能闭环", "补充异常处理和基础测试"],
                "deliverable": "可运行的练习项目和测试记录",
                "acceptance_criteria": "项目可以从 README 启动，核心流程至少有 3 个自动化测试",
                "related_gap_names": focus_names[:3],
            },
            {
                "week": 3,
                "title": "沉淀工程证据",
                "goal": "把练习升级为能展示工程能力的项目证据",
                "steps": ["补充日志、配置和接口文档", "记录性能、边界或失败场景"],
                "deliverable": "项目 README、接口示例和一份验证记录",
                "acceptance_criteria": "他人按 README 能复现，项目有可核验的截图、日志或测试结果",
                "related_gap_names": focus_names[:3],
            },
            {
                "week": 4,
                "title": "更新求职材料",
                "goal": "将项目证据转化为简历和面试表达",
                "steps": ["用结果、规模和个人职责改写项目描述", "准备 3 个面试追问的回答"],
                "deliverable": "一版带项目证据的简历条目和面试问答稿",
                "acceptance_criteria": "简历每条关键能力都有项目或测试证据，能在 2 分钟内讲清项目闭环",
                "related_gap_names": focus_names[:3],
            },
        ]
        result = {
            "role_title": requirements["role_title"],
            "summary": (
                f"样例模式找到 {sum(item['status'] == 'supported' for item in items)} 项已有证据，"
                f"{sum(item['status'] != 'supported' for item in items)} 项需要补强或人工确认。"
            ),
            "items": items,
            "action_plan": plan,
        }
        return json.dumps(result, ensure_ascii=False)
