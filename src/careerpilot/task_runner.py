"""Bounded background runner for durable CareerPilot analysis tasks."""

from __future__ import annotations

from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from math import isfinite
from threading import Event, RLock

from .extractor import ExtractionError, extract_job_requirements
from .gap_analyzer import GapAnalysisError, analyze_resume_gap
from .llm_client import (
    MockModelClient,
    ModelConfigurationError,
    ModelRequestError,
    OpenAICompatibleClient,
)
from .storage import SQLiteRepository

MAX_TASK_STEPS = 2


class TaskTimeoutError(RuntimeError):
    """Raised when a task reaches its persisted deadline at a stage boundary."""


class TaskRunner:
    """Run at most a small number of bounded tasks and persist every stage."""

    def __init__(self, repository: SQLiteRepository, settings: Mapping[str, str], max_workers: int = 2):
        self.repository = repository
        self.settings = settings
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="careerpilot")
        self._cancel_events: dict[str, Event] = {}
        self._active_task_ids: set[str] = set()
        self._lock = RLock()
        try:
            configured_timeout = float(settings.get("TASK_TIMEOUT_SECONDS", "300"))
        except ValueError:
            configured_timeout = 300.0
        self.task_timeout_seconds = (
            configured_timeout if isfinite(configured_timeout) and configured_timeout > 0 else 300.0
        )

    def start(self) -> None:
        """Resume tasks left queued or running when the API starts."""

        for task in self.repository.list_incomplete_tasks():
            if task is not None:
                self.submit(task["id"])

    def submit(self, task_id: str) -> None:
        with self._lock:
            if task_id in self._active_task_ids:
                return
            event = self._cancel_events.get(task_id)
            if event is None or event.is_set():
                self._cancel_events[task_id] = Event()
            self._active_task_ids.add(task_id)
        self.executor.submit(self._run_guarded, task_id)

    def _run_guarded(self, task_id: str) -> None:
        try:
            self._run(task_id)
        finally:
            with self._lock:
                self._active_task_ids.discard(task_id)
                self._cancel_events.pop(task_id, None)

    def cancel(self, task_id: str) -> bool:
        task = self.repository.get_task(task_id)
        if task is None or task["status"] in {"succeeded", "failed", "cancelled"}:
            return False
        with self._lock:
            event = self._cancel_events.get(task_id)
            if event is None:
                event = Event()
                self._cancel_events[task_id] = event
            event.set()
        if task["status"] == "queued":
            self._mark_cancelled(task_id)
        return True

    def shutdown(self) -> None:
        with self._lock:
            for event in self._cancel_events.values():
                event.set()
        self.executor.shutdown(wait=True, cancel_futures=True)

    def _is_cancelled(self, task_id: str) -> bool:
        with self._lock:
            event = self._cancel_events.get(task_id)
        return event is not None and event.is_set()

    def _emit(self, task_id: str, event_type: str, payload: dict) -> None:
        self.repository.append_task_event(task_id, event_type, payload)

    def _mark_cancelled(self, task_id: str) -> None:
        self.repository.update_task(
            task_id,
            status="cancelled",
            current_step="cancelled",
        )
        self._emit(task_id, "task_cancelled", {})

    def _client(self, mode: str):
        if mode == "live":
            return OpenAICompatibleClient.from_env(self.settings)
        return MockModelClient()

    def _ensure_deadline(self, task_id: str, task: dict) -> dict:
        now = datetime.now(UTC)
        deadline_at = task.get("deadline_at")
        if not deadline_at:
            started_at = now.isoformat()
            deadline = now + timedelta(seconds=self.task_timeout_seconds)
            task = self.repository.update_task(
                task_id,
                started_at=started_at,
                deadline_at=deadline.isoformat(),
            ) or task
            deadline_at = task["deadline_at"]
        if datetime.fromisoformat(deadline_at) <= now:
            raise TaskTimeoutError("task exceeded its time limit")
        return task

    def _run(self, task_id: str) -> None:
        task = self.repository.get_task(task_id)
        if task is None or task["status"] in {"succeeded", "failed", "cancelled"}:
            return
        if self._is_cancelled(task_id):
            self._mark_cancelled(task_id)
            return

        self.repository.update_task(
            task_id,
            status="running",
            current_step=task["current_step"] or "extract_requirements",
            attempts=task["attempts"] + 1,
        )
        self._emit(task_id, "task_started", {"attempt": task["attempts"] + 1})
        try:
            task = self._ensure_deadline(task_id, task)
            if task["step_index"] > MAX_TASK_STEPS:
                raise ExtractionError("task exceeded the maximum number of steps")
            job = self.repository.get_document(task["job_document_id"], include_content=True)
            resume = self.repository.get_document(task["resume_document_id"], include_content=True)
            if job is None or resume is None:
                raise ExtractionError("task input document not found")
            if job["kind"] != "job_description" or resume["kind"] != "resume":
                raise ExtractionError("task input document kinds are invalid")

            checkpoint = task["checkpoint"]
            client = self._client(task["mode"])
            job_report_id = checkpoint.get("job_report_id")
            if not job_report_id:
                saved_report = self.repository.get_report_for_task(task_id)
                if saved_report is None:
                    if self._is_cancelled(task_id):
                        self._mark_cancelled(task_id)
                        return
                    self.repository.update_task(task_id, current_step="extract_requirements", step_index=0)
                    self._emit(task_id, "step_started", {"step": "extract_requirements"})
                    analysis = extract_job_requirements(job["content"], client)
                    model_name = client.config.model_name if task["mode"] == "live" else None
                    saved_report = self.repository.add_report(
                        job_document_id=job["id"],
                        analysis=analysis,
                        mode=task["mode"],
                        model_name=model_name,
                        task_id=task_id,
                    )
                else:
                    self._emit(task_id, "step_recovered", {"step": "extract_requirements", "report_id": saved_report["id"]})
                job_report_id = saved_report["id"]
                checkpoint = {"job_report_id": job_report_id}
                self.repository.update_task(
                    task_id,
                    current_step="analyze_gap",
                    step_index=1,
                    checkpoint=checkpoint,
                )
                self._emit(task_id, "step_checkpointed", {"step": "extract_requirements", "report_id": job_report_id})

            task = self._ensure_deadline(task_id, self.repository.get_task(task_id) or task)
            if self._is_cancelled(task_id):
                self._mark_cancelled(task_id)
                return

            gap_report_id = checkpoint.get("gap_report_id")
            if not gap_report_id:
                saved_gap = self.repository.get_gap_report_for_task(task_id)
                if saved_gap is None:
                    self.repository.update_task(task_id, current_step="analyze_gap", step_index=1)
                    self._emit(task_id, "step_started", {"step": "analyze_gap"})
                    saved_job_report = self.repository.get_report(job_report_id, include_analysis=True)
                    if saved_job_report is None:
                        raise ExtractionError("checkpointed job report not found")
                    from .models import JobRequirements

                    gap_analysis = analyze_resume_gap(
                        resume["content"],
                        JobRequirements.model_validate(saved_job_report["analysis"]),
                        client,
                    )
                    model_name = client.config.model_name if task["mode"] == "live" else None
                    saved_gap = self.repository.add_gap_report(
                        job_report_id=job_report_id,
                        resume_document_id=resume["id"],
                        analysis=gap_analysis,
                        mode=task["mode"],
                        model_name=model_name,
                        task_id=task_id,
                    )
                else:
                    self._emit(task_id, "step_recovered", {"step": "analyze_gap", "gap_report_id": saved_gap["id"]})
                gap_report_id = saved_gap["id"]
                checkpoint = {"job_report_id": job_report_id, "gap_report_id": gap_report_id}
                self.repository.update_task(
                    task_id,
                    current_step="complete",
                    step_index=2,
                    checkpoint=checkpoint,
                    result_gap_report_id=gap_report_id,
                )
                self._emit(task_id, "step_checkpointed", {"step": "analyze_gap", "gap_report_id": gap_report_id})

            task = self._ensure_deadline(task_id, self.repository.get_task(task_id) or task)
            if self._is_cancelled(task_id):
                self._mark_cancelled(task_id)
                return
            self.repository.update_task(
                task_id,
                status="succeeded",
                current_step="complete",
                step_index=2,
                checkpoint=checkpoint,
                result_gap_report_id=gap_report_id,
            )
            self._emit(task_id, "task_succeeded", {"gap_report_id": gap_report_id})
        except TaskTimeoutError as exc:
            self.repository.update_task(
                task_id,
                status="failed",
                current_step="failed",
                error_type="timeout",
                error_message=str(exc),
            )
            self._emit(task_id, "task_timed_out", {"error": str(exc)})
        except (ExtractionError, GapAnalysisError) as exc:
            self.repository.update_task(
                task_id,
                status="failed",
                current_step="failed",
                error_type="contract",
                error_message=str(exc),
            )
            self._emit(task_id, "task_failed", {"error": str(exc)})
        except (ModelConfigurationError, ModelRequestError) as exc:
            self.repository.update_task(
                task_id,
                status="failed",
                current_step="failed",
                error_type="model",
                error_message=str(exc),
            )
            self._emit(task_id, "task_failed", {"error": str(exc)})
        except Exception:
            self.repository.update_task(
                task_id,
                status="failed",
                current_step="failed",
                error_type="unexpected",
                error_message="task failed unexpectedly; inspect server logs",
            )
            self._emit(task_id, "task_failed", {"error": "unexpected_failure"})
