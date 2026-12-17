"""Small SQLite repository for documents and saved reports."""

from __future__ import annotations

import json
import os
import sqlite3
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import RLock
from uuid import uuid4

from .config import PROJECT_ROOT
from .models import GapAnalysis, JobRequirements
from .role_profiles import retain_requirement_excerpts


def database_path_from_env(settings: Mapping[str, str] | None = None) -> Path | str:
    config = os.environ if settings is None else settings
    url = config.get("DATABASE_URL", "sqlite:///./runtime/careerpilot.db").strip()
    prefix = "sqlite:///"
    if not url.startswith(prefix):
        raise ValueError("DATABASE_URL must use sqlite:///...")
    raw_path = url[len(prefix) :]
    if raw_path == ":memory:":
        return raw_path
    path = Path(raw_path or "./runtime/careerpilot.db")
    return path if path.is_absolute() else PROJECT_ROOT / path


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


class SQLiteRepository:
    def __init__(self, db_path: Path | str) -> None:
        self.db_path = db_path
        self._memory_connection: sqlite3.Connection | None = None
        self._lock = RLock()

    @classmethod
    def from_env(cls, settings: Mapping[str, str] | None = None) -> SQLiteRepository:
        return cls(database_path_from_env(settings))

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        # Serialize operations on this repository, including the shared in-memory DB.
        with self._lock:
            in_memory = self.db_path == ":memory:"
            if in_memory:
                if self._memory_connection is None:
                    self._memory_connection = sqlite3.connect(":memory:", check_same_thread=False)
                connection = self._memory_connection
            else:
                Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
                connection = sqlite3.connect(self.db_path)
            try:
                connection.row_factory = sqlite3.Row
                connection.execute("PRAGMA foreign_keys = ON")
                with connection:
                    yield connection
            finally:
                if not in_memory:
                    connection.close()

    def close(self) -> None:
        with self._lock:
            if self._memory_connection is not None:
                self._memory_connection.close()
                self._memory_connection = None

    def initialize(self) -> None:
        with self._connect() as connection:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS documents (
                    id TEXT PRIMARY KEY,
                    kind TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    mime_type TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    char_count INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS reports (
                    id TEXT PRIMARY KEY,
                    job_document_id TEXT NOT NULL,
                    role_title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    requirement_count INTEGER NOT NULL,
                    analysis_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'unknown',
                    model_name TEXT,
                    task_id TEXT UNIQUE,
                    FOREIGN KEY (job_document_id) REFERENCES documents(id)
                );

                CREATE TABLE IF NOT EXISTS gap_reports (
                    id TEXT PRIMARY KEY,
                    job_report_id TEXT NOT NULL,
                    resume_document_id TEXT NOT NULL,
                    role_title TEXT NOT NULL,
                    summary TEXT NOT NULL,
                    item_count INTEGER NOT NULL,
                    analysis_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    mode TEXT NOT NULL DEFAULT 'unknown',
                    model_name TEXT,
                    generation_method TEXT NOT NULL DEFAULT 'legacy_unknown',
                    contract_version INTEGER NOT NULL DEFAULT 1,
                    task_id TEXT UNIQUE,
                    FOREIGN KEY (job_report_id) REFERENCES reports(id),
                    FOREIGN KEY (resume_document_id) REFERENCES documents(id)
                );

                CREATE TABLE IF NOT EXISTS tasks (
                    id TEXT PRIMARY KEY,
                    job_document_id TEXT NOT NULL,
                    resume_document_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    status TEXT NOT NULL,
                    current_step TEXT NOT NULL,
                    step_index INTEGER NOT NULL,
                    attempts INTEGER NOT NULL DEFAULT 0,
                    checkpoint_json TEXT NOT NULL,
                    result_gap_report_id TEXT,
                    error_type TEXT,
                    error_message TEXT,
                    started_at TEXT,
                    deadline_at TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (job_document_id) REFERENCES documents(id),
                    FOREIGN KEY (resume_document_id) REFERENCES documents(id)
                );

                CREATE TABLE IF NOT EXISTS task_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    task_id TEXT NOT NULL,
                    sequence INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(task_id, sequence),
                    FOREIGN KEY (task_id) REFERENCES tasks(id)
                );

                CREATE TABLE IF NOT EXISTS local_user (
                    id TEXT PRIMARY KEY,
                    username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    password_hash TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS auth_sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES local_user(id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS role_source_jobs (
                    id TEXT PRIMARY KEY,
                    source_id TEXT NOT NULL,
                    source_job_id TEXT NOT NULL,
                    canonical_url TEXT NOT NULL,
                    fingerprint TEXT NOT NULL,
                    company TEXT NOT NULL,
                    title TEXT NOT NULL,
                    level TEXT NOT NULL,
                    published_at TEXT,
                    collected_at TEXT NOT NULL,
                    description TEXT NOT NULL,
                    UNIQUE(source_id, source_job_id)
                );

                CREATE INDEX IF NOT EXISTS idx_role_source_jobs_fingerprint
                    ON role_source_jobs(company COLLATE NOCASE, fingerprint);

                CREATE TABLE IF NOT EXISTS role_profile_refresh_attempts (
                    id TEXT PRIMARY KEY,
                    role_id TEXT NOT NULL,
                    attempted_at TEXT NOT NULL,
                    status TEXT NOT NULL,
                    sample_count INTEGER NOT NULL DEFAULT 0,
                    unknown_date_count INTEGER NOT NULL DEFAULT 0,
                    company_count INTEGER NOT NULL DEFAULT 0,
                    reason TEXT,
                    excluded_counts_json TEXT NOT NULL DEFAULT '{}'
                );

                CREATE INDEX IF NOT EXISTS idx_role_profile_attempts_role_time
                    ON role_profile_refresh_attempts(role_id, attempted_at DESC);

                CREATE TABLE IF NOT EXISTS role_profile_versions (
                    id TEXT PRIMARY KEY,
                    role_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    sample_count INTEGER NOT NULL,
                    unknown_date_count INTEGER NOT NULL,
                    company_count INTEGER NOT NULL,
                    source_count INTEGER NOT NULL,
                    snapshot_content TEXT NOT NULL,
                    analysis_json TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS role_profile_current (
                    role_id TEXT PRIMARY KEY,
                    version_id TEXT NOT NULL,
                    FOREIGN KEY (version_id) REFERENCES role_profile_versions(id)
                );

                CREATE TABLE IF NOT EXISTS role_profile_jobs (
                    version_id TEXT NOT NULL,
                    source_job_record_id TEXT NOT NULL,
                    included_in_window INTEGER NOT NULL,
                    source_id TEXT NOT NULL DEFAULT '',
                    source_job_id TEXT NOT NULL DEFAULT '',
                    canonical_url TEXT NOT NULL DEFAULT '',
                    company TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL DEFAULT '',
                    published_at TEXT,
                    PRIMARY KEY(version_id, source_job_record_id),
                    FOREIGN KEY (version_id) REFERENCES role_profile_versions(id),
                    FOREIGN KEY (source_job_record_id) REFERENCES role_source_jobs(id)
                );

                CREATE TABLE IF NOT EXISTS role_profile_skills (
                    version_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    skill_id TEXT NOT NULL,
                    is_requirement INTEGER NOT NULL DEFAULT 1,
                    skill_name TEXT NOT NULL,
                    category TEXT NOT NULL,
                    mention_job_count INTEGER NOT NULL,
                    company_count INTEGER NOT NULL,
                    required_job_count INTEGER NOT NULL,
                    preferred_job_count INTEGER NOT NULL,
                    optional_job_count INTEGER NOT NULL,
                    alternative_job_count INTEGER NOT NULL DEFAULT 0,
                    company_intro_job_count INTEGER NOT NULL,
                    typical_quote TEXT NOT NULL,
                    PRIMARY KEY(version_id, skill_id),
                    UNIQUE(version_id, position),
                    FOREIGN KEY (version_id) REFERENCES role_profile_versions(id)
                );

                CREATE TABLE IF NOT EXISTS role_profile_evidence (
                    version_id TEXT NOT NULL,
                    skill_id TEXT NOT NULL,
                    source_job_record_id TEXT NOT NULL,
                    evidence_kind TEXT NOT NULL,
                    relation TEXT NOT NULL DEFAULT 'single',
                    quote TEXT NOT NULL,
                    included_in_window INTEGER NOT NULL,
                    PRIMARY KEY(version_id, skill_id, source_job_record_id),
                    FOREIGN KEY (version_id, skill_id)
                        REFERENCES role_profile_skills(version_id, skill_id),
                    FOREIGN KEY (source_job_record_id) REFERENCES role_source_jobs(id)
                );

                CREATE TABLE IF NOT EXISTS report_skill_links (
                    report_id TEXT NOT NULL,
                    position INTEGER NOT NULL,
                    skill_id TEXT NOT NULL,
                    requirement_name TEXT NOT NULL,
                    source_quote TEXT NOT NULL,
                    user_edited INTEGER NOT NULL DEFAULT 0,
                    PRIMARY KEY(report_id, position),
                    FOREIGN KEY (report_id) REFERENCES reports(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_documents_created_at
                    ON documents(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_reports_created_at
                    ON reports(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_gap_reports_created_at
                    ON gap_reports(created_at DESC);
                CREATE INDEX IF NOT EXISTS idx_tasks_updated_at
                    ON tasks(updated_at DESC);
                CREATE INDEX IF NOT EXISTS idx_task_events_task_id
                    ON task_events(task_id, sequence);
                CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires_at
                    ON auth_sessions(expires_at);
                """
            )
            user_schema = connection.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'local_user'"
            ).fetchone()
            normalized_user_schema = " ".join((user_schema["sql"] or "").lower().split())
            if "check (id = 'local')" in normalized_user_schema:
                # Preserve the original account and its sessions while removing the
                # old one-account constraint. Existing records remain in the same
                # shared local workspace.
                connection.execute("ALTER TABLE auth_sessions RENAME TO auth_sessions_legacy")
                connection.execute("ALTER TABLE local_user RENAME TO local_user_legacy")
                connection.execute(
                    """
                    CREATE TABLE local_user (
                        id TEXT PRIMARY KEY,
                        username TEXT NOT NULL COLLATE NOCASE UNIQUE,
                        email TEXT NOT NULL COLLATE NOCASE UNIQUE,
                        password_hash TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT INTO local_user (id, username, email, password_hash, created_at)
                    SELECT id, username, email, password_hash, created_at
                    FROM local_user_legacy
                    """
                )
                connection.execute(
                    """
                    CREATE TABLE auth_sessions (
                        token_hash TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        expires_at TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (user_id) REFERENCES local_user(id) ON DELETE CASCADE
                    )
                    """
                )
                connection.execute(
                    """
                    INSERT INTO auth_sessions (token_hash, user_id, expires_at, created_at)
                    SELECT token_hash, user_id, expires_at, created_at
                    FROM auth_sessions_legacy
                    """
                )
                connection.execute("DROP TABLE auth_sessions_legacy")
                connection.execute("DROP TABLE local_user_legacy")
                connection.execute(
                    "CREATE INDEX IF NOT EXISTS idx_auth_sessions_expires_at ON auth_sessions(expires_at)"
                )
            # Additive migration: historical reports have unknown provenance.
            columns = {row["name"] for row in connection.execute("PRAGMA table_info(reports)")}
            if "mode" not in columns:
                connection.execute(
                    "ALTER TABLE reports ADD COLUMN mode TEXT NOT NULL DEFAULT 'unknown'"
                )
            if "model_name" not in columns:
                connection.execute("ALTER TABLE reports ADD COLUMN model_name TEXT")
            if "task_id" not in columns:
                connection.execute("ALTER TABLE reports ADD COLUMN task_id TEXT")
            for column, definition in (
                ("role_id", "TEXT"),
                ("profile_version_id", "TEXT"),
                ("generation_method", "TEXT NOT NULL DEFAULT 'model_extraction'"),
                ("user_edited", "INTEGER NOT NULL DEFAULT 0"),
            ):
                if column not in columns:
                    connection.execute(f"ALTER TABLE reports ADD COLUMN {column} {definition}")
            profile_job_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(role_profile_jobs)")
            }
            for column, definition in (
                ("source_id", "TEXT NOT NULL DEFAULT ''"),
                ("source_job_id", "TEXT NOT NULL DEFAULT ''"),
                ("canonical_url", "TEXT NOT NULL DEFAULT ''"),
                ("company", "TEXT NOT NULL DEFAULT ''"),
                ("title", "TEXT NOT NULL DEFAULT ''"),
                ("published_at", "TEXT"),
            ):
                if column not in profile_job_columns:
                    connection.execute(f"ALTER TABLE role_profile_jobs ADD COLUMN {column} {definition}")
            connection.execute(
                """UPDATE role_profile_jobs SET
                   source_id = (SELECT source_id FROM role_source_jobs WHERE id = source_job_record_id),
                   source_job_id = (SELECT source_job_id FROM role_source_jobs WHERE id = source_job_record_id),
                   canonical_url = (SELECT canonical_url FROM role_source_jobs WHERE id = source_job_record_id),
                   company = (SELECT company FROM role_source_jobs WHERE id = source_job_record_id),
                   title = (SELECT title FROM role_source_jobs WHERE id = source_job_record_id),
                   published_at = (SELECT published_at FROM role_source_jobs WHERE id = source_job_record_id)
                   WHERE company = ''"""
            )
            profile_skill_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(role_profile_skills)")
            }
            if "alternative_job_count" not in profile_skill_columns:
                connection.execute(
                    "ALTER TABLE role_profile_skills ADD COLUMN alternative_job_count INTEGER NOT NULL DEFAULT 0"
                )
            profile_evidence_columns = {
                row["name"] for row in connection.execute("PRAGMA table_info(role_profile_evidence)")
            }
            if "relation" not in profile_evidence_columns:
                connection.execute(
                    "ALTER TABLE role_profile_evidence ADD COLUMN relation TEXT NOT NULL DEFAULT 'single'"
                )
            gap_columns = {row["name"] for row in connection.execute("PRAGMA table_info(gap_reports)")}
            if "generation_method" not in gap_columns:
                connection.execute(
                    "ALTER TABLE gap_reports ADD COLUMN generation_method TEXT NOT NULL DEFAULT 'legacy_unknown'"
                )
            if "contract_version" not in gap_columns:
                connection.execute(
                    "ALTER TABLE gap_reports ADD COLUMN contract_version INTEGER NOT NULL DEFAULT 1"
                )
            if "task_id" not in gap_columns:
                connection.execute("ALTER TABLE gap_reports ADD COLUMN task_id TEXT")
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_reports_task_id ON reports(task_id)"
            )
            connection.execute(
                "CREATE UNIQUE INDEX IF NOT EXISTS idx_gap_reports_task_id ON gap_reports(task_id)"
            )
            task_columns = {row["name"] for row in connection.execute("PRAGMA table_info(tasks)")}
            for column, definition in (
                ("error_type", "TEXT"),
                ("started_at", "TEXT"),
                ("deadline_at", "TEXT"),
            ):
                if column not in task_columns:
                    connection.execute(f"ALTER TABLE tasks ADD COLUMN {column} {definition}")
            connection.execute(
                "DELETE FROM auth_sessions WHERE expires_at <= ?", (_utc_now(),)
            )

    def has_local_user(self) -> bool:
        with self._connect() as connection:
            row = connection.execute("SELECT 1 FROM local_user LIMIT 1").fetchone()
        return row is not None

    def create_local_user(
        self, *, username: str, email: str, password_hash: str
    ) -> dict | None:
        user_id = uuid4().hex
        created_at = _utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO local_user (id, username, email, password_hash, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, username, email, password_hash, created_at),
            )
            row = connection.execute(
                "SELECT id, username, email, created_at FROM local_user WHERE id = ?",
                (user_id,),
            ).fetchone()
        return dict(row) if row else None

    def get_local_user(self, identifier: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT id, username, email, password_hash, created_at
                FROM local_user
                WHERE username = ? COLLATE NOCASE OR email = ? COLLATE NOCASE
                LIMIT 1
                """,
                (identifier, identifier),
            ).fetchone()
        return dict(row) if row else None

    def get_local_user_for_session(self, token_hash: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT local_user.id, local_user.username, local_user.email
                FROM auth_sessions
                JOIN local_user ON local_user.id = auth_sessions.user_id
                WHERE auth_sessions.token_hash = ? AND auth_sessions.expires_at > ?
                LIMIT 1
                """,
                (token_hash, _utc_now()),
            ).fetchone()
        return dict(row) if row else None

    def create_local_session(
        self, *, user_id: str, token_hash: str, expires_at: str
    ) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO auth_sessions (token_hash, user_id, expires_at, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (token_hash, user_id, expires_at, _utc_now()),
            )

    def delete_local_session(self, token_hash: str) -> None:
        with self._connect() as connection:
            connection.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))

    def add_document(
        self,
        *,
        kind: str,
        source_name: str,
        mime_type: str,
        size_bytes: int,
        content: str,
    ) -> dict:
        document_id = uuid4().hex
        created_at = _utc_now()
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO documents
                    (id, kind, source_name, mime_type, size_bytes, char_count, content, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    document_id,
                    kind,
                    source_name,
                    mime_type,
                    size_bytes,
                    len(content),
                    content,
                    created_at,
                ),
            )
        return self.get_document(document_id, include_content=False)

    def get_document(self, document_id: str, *, include_content: bool = True) -> dict | None:
        columns = (
            "*"
            if include_content
            else "id, kind, source_name, mime_type, size_bytes, char_count, created_at"
        )
        with self._connect() as connection:
            row = connection.execute(
                f"SELECT {columns} FROM documents WHERE id = ?",
                (document_id,),
            ).fetchone()
        return dict(row) if row else None

    def list_documents(self) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, kind, source_name, mime_type, size_bytes, char_count, created_at
                FROM documents ORDER BY created_at DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_document_if_unreferenced(self, document_id: str) -> bool:
        """Delete a document only when no report or task still depends on it."""

        with self._connect() as connection:
            document = connection.execute(
                "SELECT id FROM documents WHERE id = ?",
                (document_id,),
            ).fetchone()
            if document is None:
                return False
            reference = connection.execute(
                """
                SELECT 1 FROM reports WHERE job_document_id = ?
                UNION ALL
                SELECT 1 FROM gap_reports WHERE resume_document_id = ?
                UNION ALL
                SELECT 1 FROM tasks WHERE job_document_id = ? OR resume_document_id = ?
                LIMIT 1
                """,
                (document_id, document_id, document_id, document_id),
            ).fetchone()
            if reference is not None:
                raise ValueError("cannot delete a document while it is referenced by saved work")
            cursor = connection.execute("DELETE FROM documents WHERE id = ?", (document_id,))
        return cursor.rowcount > 0

    def add_report(
        self,
        *,
        job_document_id: str,
        analysis: JobRequirements,
        mode: str = "unknown",
        model_name: str | None = None,
        task_id: str | None = None,
    ) -> dict:
        if mode not in {"mock", "live", "unknown"}:
            raise ValueError("invalid report mode")
        report_id = uuid4().hex
        created_at = _utc_now()
        payload = analysis.model_dump_json()
        with self._connect() as connection:
            existing = None
            if task_id:
                existing = connection.execute(
                    "SELECT id FROM reports WHERE task_id = ?",
                    (task_id,),
                ).fetchone()
            if existing is not None:
                report_id = existing["id"]
            else:
                connection.execute(
                    """
                    INSERT INTO reports
                        (id, job_document_id, role_title, summary, requirement_count, analysis_json,
                         created_at, mode, model_name, task_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        report_id,
                        job_document_id,
                        analysis.role_title,
                        analysis.summary,
                        len(analysis.requirements),
                        payload,
                        created_at,
                        mode,
                        model_name,
                        task_id,
                    ),
                )
        return self.get_report(report_id, include_analysis=False)

    def get_report_for_task(self, task_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id FROM reports WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        return self.get_report(row["id"], include_analysis=False) if row else None

    def get_report(self, report_id: str, *, include_analysis: bool = True) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM reports WHERE id = ?",
                (report_id,),
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        raw_analysis = result.pop("analysis_json")
        if include_analysis:
            result["analysis"] = json.loads(raw_analysis)
        return result

    def list_reports(self) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, job_document_id, role_title, summary, requirement_count, created_at,
                       mode, model_name, role_id, profile_version_id, generation_method, user_edited
                FROM reports ORDER BY created_at DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def update_report_analysis(self, report_id: str, analysis: JobRequirements) -> dict | None:
        """Save user-confirmed job requirements while preserving the report identity."""

        with self._connect() as connection:
            previous = connection.execute(
                "SELECT analysis_json, profile_version_id FROM reports WHERE id = ?",
                (report_id,),
            ).fetchone()
            if previous is None:
                return None
            old_analysis = JobRequirements.model_validate(json.loads(previous["analysis_json"]))
            edited = old_analysis.model_dump(mode="json") != analysis.model_dump(mode="json")
            existing_gap = connection.execute(
                "SELECT 1 FROM gap_reports WHERE job_report_id = ? LIMIT 1",
                (report_id,),
            ).fetchone()
            if existing_gap is not None:
                raise ValueError(
                    "cannot edit job requirements after a gap report exists; create a new analysis"
                )

            active_tasks = connection.execute(
                "SELECT checkpoint_json FROM tasks WHERE status IN ('queued', 'running')"
            ).fetchall()
            for row in active_tasks:
                try:
                    checkpoint = json.loads(row["checkpoint_json"])
                except (TypeError, json.JSONDecodeError):
                    continue
                if checkpoint.get("job_report_id") == report_id:
                    raise ValueError(
                        "cannot edit job requirements while an analysis task is queued or running"
                    )

            cursor = connection.execute(
                """
                UPDATE reports
                SET role_title = ?, summary = ?, requirement_count = ?, analysis_json = ?,
                    user_edited = CASE WHEN profile_version_id IS NOT NULL AND ? THEN 1 ELSE user_edited END
                WHERE id = ?
                """,
                (
                    analysis.role_title,
                    analysis.summary,
                    len(analysis.requirements),
                    analysis.model_dump_json(),
                    int(edited),
                    report_id,
                ),
            )
            if cursor.rowcount == 0:
                return None
            if previous["profile_version_id"] is not None:
                links = connection.execute(
                    """SELECT position, skill_id, requirement_name, source_quote, user_edited
                       FROM report_skill_links WHERE report_id = ? ORDER BY position""",
                    (report_id,),
                ).fetchall()
                unmatched = set(range(len(analysis.requirements)))
                remapped = []
                for link in links:
                    match_index = next(
                        (
                            index
                            for index in sorted(unmatched)
                            if analysis.requirements[index].name == link["requirement_name"]
                        ),
                        None,
                    )
                    if match_index is None:
                        match_index = next(
                            (
                                index
                                for index in sorted(unmatched)
                                if analysis.requirements[index].source_quote == link["source_quote"]
                            ),
                            None,
                        )
                    if match_index is None:
                        continue
                    unmatched.remove(match_index)
                    requirement = analysis.requirements[match_index]
                    remapped.append(
                        (
                            report_id, match_index, link["skill_id"], requirement.name,
                            requirement.source_quote,
                            int(bool(link["user_edited"]) or requirement.name != link["requirement_name"]
                                or requirement.source_quote != link["source_quote"]),
                        )
                    )
                connection.execute("DELETE FROM report_skill_links WHERE report_id = ?", (report_id,))
                connection.executemany(
                    """INSERT INTO report_skill_links
                       (report_id, position, skill_id, requirement_name, source_quote, user_edited)
                       VALUES (?, ?, ?, ?, ?, ?)""",
                    remapped,
                )
        return self.get_report(report_id, include_analysis=False)

    def add_gap_report(
        self,
        *,
        job_report_id: str,
        resume_document_id: str,
        analysis: GapAnalysis,
        mode: str = "unknown",
        model_name: str | None = None,
        task_id: str | None = None,
        generation_method: str | None = None,
    ) -> dict:
        if mode not in {"mock", "live", "unknown"}:
            raise ValueError("invalid gap report mode")
        report_id = uuid4().hex
        created_at = _utc_now()
        payload = analysis.model_dump_json()
        generation_method = generation_method or (
            "mock_resume_analysis" if mode == "mock" else "live_model_analysis"
        )
        with self._connect() as connection:
            existing = None
            if task_id:
                existing = connection.execute(
                    "SELECT id FROM gap_reports WHERE task_id = ?",
                    (task_id,),
                ).fetchone()
            if existing is not None:
                report_id = existing["id"]
            else:
                connection.execute(
                    """
                    INSERT INTO gap_reports
                        (id, job_report_id, resume_document_id, role_title, summary, item_count,
                         analysis_json, created_at, mode, model_name, generation_method, contract_version, task_id)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        report_id,
                        job_report_id,
                        resume_document_id,
                        analysis.role_title,
                        analysis.summary,
                        len(analysis.items),
                        payload,
                        created_at,
                        mode,
                        model_name,
                        generation_method,
                        2,
                        task_id,
                    ),
                )
        return self.get_gap_report(report_id, include_analysis=False)

    def get_gap_report_for_task(self, task_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT id FROM gap_reports WHERE task_id = ?",
                (task_id,),
            ).fetchone()
        return self.get_gap_report(row["id"], include_analysis=False) if row else None

    def get_gap_report(self, report_id: str, *, include_analysis: bool = True) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM gap_reports WHERE id = ?",
                (report_id,),
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        with self._connect() as connection:
            source_report = connection.execute(
                "SELECT role_id, profile_version_id FROM reports WHERE id = ?",
                (result["job_report_id"],),
            ).fetchone()
        if source_report:
            result["role_id"] = source_report["role_id"]
            result["profile_version_id"] = source_report["profile_version_id"]
        raw_analysis = result.pop("analysis_json")
        if include_analysis:
            result["analysis"] = json.loads(raw_analysis)
        return result

    def list_gap_reports(self) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT g.id, g.job_report_id, g.resume_document_id, g.role_title, g.summary, g.item_count,
                       g.created_at, g.mode, g.model_name, g.generation_method, g.contract_version,
                       r.role_id, r.profile_version_id
                FROM gap_reports g LEFT JOIN reports r ON r.id = g.job_report_id
                ORDER BY g.created_at DESC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def delete_gap_report(self, report_id: str) -> bool:
        """Delete one analysis result while retaining source documents and job extraction history."""

        with self._connect() as connection:
            if self._task_references_gap_report(connection, report_id):
                raise ValueError("cannot delete a gap report referenced by task history")
            cursor = connection.execute("DELETE FROM gap_reports WHERE id = ?", (report_id,))
        return cursor.rowcount > 0

    @staticmethod
    def _task_references_gap_report(connection: sqlite3.Connection, report_id: str) -> bool:
        rows = connection.execute(
            "SELECT result_gap_report_id, checkpoint_json FROM tasks"
        ).fetchall()
        for row in rows:
            if row["result_gap_report_id"] == report_id:
                return True
            try:
                checkpoint = json.loads(row["checkpoint_json"])
            except (TypeError, json.JSONDecodeError):
                continue
            if checkpoint.get("gap_report_id") == report_id:
                return True
        return False

    def delete_gap_report_and_sources(self, report_id: str) -> bool:
        """Delete one analysis and unreferenced source data as one transaction.

        Shared source documents are retained when another report or task still
        references them. Task history is never deleted as a side effect of this
        operation. Running tasks block the operation so their inputs cannot
        disappear underneath the worker.
        """

        with self._connect() as connection:
            gap = connection.execute(
                "SELECT job_report_id, resume_document_id FROM gap_reports WHERE id = ?",
                (report_id,),
            ).fetchone()
            if gap is None:
                return False

            if self._task_references_gap_report(connection, report_id):
                raise ValueError("cannot delete a gap report referenced by task history")

            report = connection.execute(
                "SELECT job_document_id FROM reports WHERE id = ?",
                (gap["job_report_id"],),
            ).fetchone()
            if report is None:
                connection.execute("DELETE FROM gap_reports WHERE id = ?", (report_id,))
                return True

            job_document_id = report["job_document_id"]
            resume_document_id = gap["resume_document_id"]
            active_task = connection.execute(
                """
                SELECT 1 FROM tasks
                WHERE status IN ('queued', 'running')
                  AND (job_document_id = ? OR resume_document_id = ?)
                LIMIT 1
                """,
                (job_document_id, resume_document_id),
            ).fetchone()
            if active_task is not None:
                raise ValueError("cannot delete inputs while a task is queued or running")

            connection.execute("DELETE FROM gap_reports WHERE id = ?", (report_id,))

            remaining_for_report = connection.execute(
                "SELECT 1 FROM gap_reports WHERE job_report_id = ? LIMIT 1",
                (gap["job_report_id"],),
            ).fetchone()
            if remaining_for_report is None:
                connection.execute("DELETE FROM reports WHERE id = ?", (gap["job_report_id"],))

            remaining_job_references = connection.execute(
                """
                SELECT 1 FROM reports WHERE job_document_id = ?
                UNION ALL
                SELECT 1 FROM tasks WHERE job_document_id = ? OR resume_document_id = ?
                LIMIT 1
                """,
                (job_document_id, job_document_id, job_document_id),
            ).fetchone()
            if remaining_job_references is None:
                connection.execute("DELETE FROM documents WHERE id = ?", (job_document_id,))

            remaining_resume_references = connection.execute(
                """
                SELECT 1 FROM gap_reports WHERE resume_document_id = ?
                UNION ALL
                SELECT 1 FROM tasks WHERE job_document_id = ? OR resume_document_id = ?
                LIMIT 1
                """,
                (resume_document_id, resume_document_id, resume_document_id),
            ).fetchone()
            if remaining_resume_references is None:
                connection.execute("DELETE FROM documents WHERE id = ?", (resume_document_id,))

        return True

    def create_task(
        self,
        *,
        job_document_id: str,
        resume_document_id: str,
        mode: str,
        job_report_id: str | None = None,
    ) -> dict:
        if mode not in {"mock", "live"}:
            raise ValueError("invalid task mode")
        task_id = uuid4().hex
        now = _utc_now()
        checkpoint = {"job_report_id": job_report_id} if job_report_id else {}
        current_step = "analyze_gap" if job_report_id else "queued"
        step_index = 1 if job_report_id else 0
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO tasks
                    (id, job_document_id, resume_document_id, mode, status, current_step,
                     step_index, attempts, checkpoint_json, result_gap_report_id, error_message,
                     error_type, started_at, deadline_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, 'queued', ?, ?, 0, ?, NULL, NULL, NULL, NULL, NULL, ?, ?)
                """,
                (
                    task_id,
                    job_document_id,
                    resume_document_id,
                    mode,
                    current_step,
                    step_index,
                    json.dumps(checkpoint, ensure_ascii=False),
                    now,
                    now,
                ),
            )
        self.append_task_event(task_id, "task_queued", {})
        return self.get_task(task_id)

    def get_task(self, task_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT * FROM tasks WHERE id = ?",
                (task_id,),
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["checkpoint"] = json.loads(result.pop("checkpoint_json"))
        return result

    def list_incomplete_tasks(self) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT id FROM tasks WHERE status IN ('queued', 'running') ORDER BY created_at"
            ).fetchall()
        return [self.get_task(row["id"]) for row in rows]

    def list_tasks(self, *, active_only: bool = False) -> list[dict]:
        """List durable tasks, optionally limited to queued or running work."""

        query = "SELECT id FROM tasks"
        if active_only:
            query += " WHERE status IN ('queued', 'running')"
        query += " ORDER BY created_at DESC"
        with self._connect() as connection:
            rows = connection.execute(query).fetchall()
        return [self.get_task(row["id"]) for row in rows]

    def update_task(
        self,
        task_id: str,
        *,
        status: str | None = None,
        current_step: str | None = None,
        step_index: int | None = None,
        attempts: int | None = None,
        checkpoint: dict | None = None,
        result_gap_report_id: str | None = None,
        error_type: str | None = None,
        error_message: str | None = None,
        started_at: str | None = None,
        deadline_at: str | None = None,
    ) -> dict | None:
        fields = {}
        for name, value in (
            ("status", status),
            ("current_step", current_step),
            ("step_index", step_index),
            ("attempts", attempts),
        ):
            if value is not None:
                fields[name] = value
        if checkpoint is not None:
            fields["checkpoint_json"] = json.dumps(checkpoint, ensure_ascii=False)
        if result_gap_report_id is not None:
            fields["result_gap_report_id"] = result_gap_report_id
        if error_type is not None:
            fields["error_type"] = error_type
        if error_message is not None:
            fields["error_message"] = error_message
        if started_at is not None:
            fields["started_at"] = started_at
        if deadline_at is not None:
            fields["deadline_at"] = deadline_at
        fields["updated_at"] = _utc_now()
        assignments = ", ".join(f"{name} = ?" for name in fields)
        with self._connect() as connection:
            cursor = connection.execute(
                f"UPDATE tasks SET {assignments} WHERE id = ?",
                (*fields.values(), task_id),
            )
            if cursor.rowcount == 0:
                return None
        return self.get_task(task_id)

    def retry_task(self, task_id: str) -> dict | None:
        task = self.get_task(task_id)
        if task is None:
            return None
        if task["status"] != "failed":
            raise ValueError("only failed tasks can be retried")
        checkpoint = task["checkpoint"]
        if checkpoint.get("gap_report_id"):
            current_step, step_index = "complete", 2
        elif checkpoint.get("job_report_id"):
            current_step, step_index = "analyze_gap", 1
        else:
            current_step, step_index = "extract_requirements", 0
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE tasks
                SET status = 'queued', current_step = ?, step_index = ?,
                    error_type = NULL, error_message = NULL, started_at = NULL,
                    deadline_at = NULL, updated_at = ?
                WHERE id = ?
                """,
                (current_step, step_index, _utc_now(), task_id),
            )
        self.append_task_event(
            task_id,
            "task_requeued",
            {"resume_step": current_step, "step_index": step_index},
        )
        return self.get_task(task_id)

    def append_task_event(self, task_id: str, event_type: str, payload: dict) -> dict:
        with self._connect() as connection:
            row = connection.execute(
                "SELECT COALESCE(MAX(sequence), 0) + 1 AS next_sequence FROM task_events WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            sequence = int(row["next_sequence"])
            created_at = _utc_now()
            cursor = connection.execute(
                """
                INSERT INTO task_events
                    (task_id, sequence, event_type, payload_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (task_id, sequence, event_type, json.dumps(payload, ensure_ascii=False), created_at),
            )
            event_id = int(cursor.lastrowid)
        return {
            "id": event_id,
            "task_id": task_id,
            "sequence": sequence,
            "event_type": event_type,
            "payload": payload,
            "created_at": created_at,
        }

    def list_task_events(self, task_id: str, *, after_sequence: int = 0) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT id, task_id, sequence, event_type, payload_json, created_at
                FROM task_events WHERE task_id = ? AND sequence > ? ORDER BY sequence
                """,
                (task_id, after_sequence),
            ).fetchall()
        return [
            {
                **dict(row),
                "payload": json.loads(row["payload_json"]),
            }
            for row in rows
        ]

    def ingest_role_source_jobs(self, records: list[dict]) -> dict[str, int]:
        """Idempotently import normalized jobs with source, URL and text de-duplication."""

        counts = {"inserted": 0, "updated": 0, "duplicate_source": 0, "duplicate_url": 0, "duplicate_text": 0}
        with self._connect() as connection:
            for record in records:
                description_excerpt = retain_requirement_excerpts(record["description"])
                exact = connection.execute(
                    """SELECT id, fingerprint, canonical_url, company, title, level, published_at, description
                       FROM role_source_jobs WHERE source_id = ? AND source_job_id = ?""",
                    (record["source_id"], record["source_job_id"]),
                ).fetchone()
                if exact is not None:
                    unchanged = (
                        exact["fingerprint"] == record["fingerprint"]
                        and exact["canonical_url"] == record["canonical_url"]
                        and exact["company"] == record["company"]
                        and exact["title"] == record["title"]
                        and exact["level"] == record["level"]
                        and exact["published_at"] == record["published_at"]
                        and exact["description"] == description_excerpt
                    )
                    connection.execute(
                        """UPDATE role_source_jobs SET canonical_url = ?, fingerprint = ?, company = ?,
                           title = ?, level = ?, published_at = ?, collected_at = ?, description = ?
                           WHERE id = ?""",
                        (
                            record["canonical_url"], record["fingerprint"], record["company"],
                            record["title"], record["level"], record["published_at"],
                            record["collected_at"], description_excerpt, exact["id"],
                        ),
                    )
                    counts["duplicate_source" if unchanged else "updated"] += 1
                    continue
                same_url = connection.execute(
                    "SELECT id FROM role_source_jobs WHERE canonical_url = ?",
                    (record["canonical_url"],),
                ).fetchone()
                if same_url is not None:
                    counts["duplicate_url"] += 1
                    continue
                same_text = connection.execute(
                    """SELECT id FROM role_source_jobs
                       WHERE company = ? COLLATE NOCASE AND fingerprint = ? LIMIT 1""",
                    (record["company"], record["fingerprint"]),
                ).fetchone()
                if same_text is not None:
                    counts["duplicate_text"] += 1
                    continue
                connection.execute(
                    """INSERT INTO role_source_jobs
                       (id, source_id, source_job_id, canonical_url, fingerprint, company, title,
                        level, published_at, collected_at, description)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        uuid4().hex, record["source_id"], record["source_job_id"],
                        record["canonical_url"], record["fingerprint"], record["company"],
                        record["title"], record["level"], record["published_at"],
                        record["collected_at"], description_excerpt,
                    ),
                )
                counts["inserted"] += 1
        return counts

    def list_role_source_jobs(self) -> list[dict]:
        with self._connect() as connection:
            rows = connection.execute(
                """SELECT id AS record_id, source_id, source_job_id, canonical_url, fingerprint,
                   company, title, level, published_at, collected_at, description
                   FROM role_source_jobs ORDER BY collected_at, source_job_id"""
            ).fetchall()
        return [dict(row) for row in rows]

    def record_role_refresh_attempt(
        self,
        *,
        role_id: str,
        attempt_status: str,
        sample_count: int = 0,
        unknown_date_count: int = 0,
        company_count: int = 0,
        reason: str | None = None,
        excluded_counts: dict | None = None,
    ) -> dict:
        if attempt_status not in {"published", "insufficient", "failed"}:
            raise ValueError("invalid role refresh status")
        attempt = {
            "id": uuid4().hex,
            "role_id": role_id,
            "attempted_at": _utc_now(),
            "status": attempt_status,
            "sample_count": sample_count,
            "unknown_date_count": unknown_date_count,
            "company_count": company_count,
            "reason": reason,
            "excluded_counts": excluded_counts or {},
        }
        with self._connect() as connection:
            connection.execute(
                """INSERT INTO role_profile_refresh_attempts
                   (id, role_id, attempted_at, status, sample_count, unknown_date_count,
                    company_count, reason, excluded_counts_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    attempt["id"], attempt["role_id"], attempt["attempted_at"], attempt["status"],
                    attempt["sample_count"], attempt["unknown_date_count"], attempt["company_count"],
                    attempt["reason"], json.dumps(attempt["excluded_counts"], ensure_ascii=False),
                ),
            )
        return attempt

    def publish_role_profile(self, *, profile: dict, snapshot_content: str, analysis: JobRequirements) -> dict:
        """Atomically publish an immutable role-profile version and its evidence."""

        version_id = uuid4().hex
        created_at = _utc_now()
        relevant_jobs = [
            *[{**item, "included_in_window": True} for item in profile["jobs"]],
            *[{**item, "included_in_window": False} for item in profile["unknown_date_jobs"]],
        ]
        with self._connect() as connection:
            job_records = connection.execute(
                "SELECT id, source_id, source_job_id FROM role_source_jobs"
            ).fetchall()
            job_ids = {
                (row["source_id"], row["source_job_id"]): row["id"]
                for row in job_records
            }
            for posting in relevant_jobs:
                if (posting["source_id"], posting["source_job_id"]) not in job_ids:
                    raise ValueError("role profile references a source posting that was not imported")
            connection.execute(
                """INSERT INTO role_profile_versions
                   (id, role_id, created_at, sample_count, unknown_date_count, company_count,
                    source_count, snapshot_content, analysis_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    version_id, profile["role_id"], created_at, profile["sample_count"],
                    profile["unknown_date_count"], profile["company_count"],
                    len({item["source_id"] for item in profile["jobs"]}),
                    snapshot_content, analysis.model_dump_json(),
                ),
            )
            for posting in relevant_jobs:
                record_id = job_ids[(posting["source_id"], posting["source_job_id"])]
                connection.execute(
                    """INSERT INTO role_profile_jobs
                       (version_id, source_job_record_id, included_in_window, source_id, source_job_id,
                        canonical_url, company, title, published_at)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        version_id, record_id, int(posting["included_in_window"]),
                        posting["source_id"], posting["source_job_id"], posting["canonical_url"],
                        posting["company"], posting["title"], posting["published_at"],
                    ),
                )
            for position, skill in enumerate(profile["all_skills"]):
                connection.execute(
                    """INSERT INTO role_profile_skills
                       (version_id, position, skill_id, is_requirement, skill_name, category, mention_job_count,
                        company_count, required_job_count, preferred_job_count, optional_job_count,
                        alternative_job_count, company_intro_job_count, typical_quote)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        version_id, position, skill["skill_id"], int(skill["mention_job_count"] > 0),
                        skill["skill_name"],
                        skill["category"], skill["mention_job_count"], skill["company_count"],
                        skill["required_job_count"], skill["preferred_job_count"],
                        skill["optional_job_count"], skill["alternative_job_count"], skill["company_intro_job_count"],
                        skill["typical_quote"],
                    ),
                )
                for evidence in skill["evidence"]:
                    record_id = job_ids[(evidence["source_id"], evidence["source_job_id"])]
                    connection.execute(
                        """INSERT INTO role_profile_evidence
                           (version_id, skill_id, source_job_record_id, evidence_kind, relation, quote, included_in_window)
                           VALUES (?, ?, ?, ?, ?, ?, ?)""",
                        (
                            version_id, skill["skill_id"], record_id, evidence["kind"],
                            evidence["relation"], evidence["quote"], int(evidence["included_in_window"]),
                        ),
                    )
            connection.execute(
                """INSERT INTO role_profile_current (role_id, version_id) VALUES (?, ?)
                   ON CONFLICT(role_id) DO UPDATE SET version_id = excluded.version_id""",
                (profile["role_id"], version_id),
            )
            connection.execute(
                """INSERT INTO role_profile_refresh_attempts
                   (id, role_id, attempted_at, status, sample_count, unknown_date_count,
                    company_count, reason, excluded_counts_json)
                   VALUES (?, ?, ?, 'published', ?, ?, ?, NULL, ?)""",
                (
                    uuid4().hex, profile["role_id"], created_at, profile["sample_count"],
                    profile["unknown_date_count"], profile["company_count"],
                    json.dumps(profile["excluded_counts"], ensure_ascii=False),
                ),
            )
        return self.get_role_profile_status(profile["role_id"])

    def get_role_profile_status(self, role_id: str) -> dict:
        with self._connect() as connection:
            version = connection.execute(
                """SELECT v.id AS version_id, v.role_id, v.created_at, v.sample_count,
                   v.unknown_date_count, v.company_count, v.source_count
                   FROM role_profile_current c JOIN role_profile_versions v ON v.id = c.version_id
                   WHERE c.role_id = ?""",
                (role_id,),
            ).fetchone()
            attempt = connection.execute(
                """SELECT id, role_id, attempted_at, status, sample_count, unknown_date_count,
                   company_count, reason, excluded_counts_json
                   FROM role_profile_refresh_attempts WHERE role_id = ?
                   ORDER BY attempted_at DESC LIMIT 1""",
                (role_id,),
            ).fetchone()
        result = {"version": dict(version) if version else None, "attempt": None}
        if attempt:
            result["attempt"] = dict(attempt)
            result["attempt"]["excluded_counts"] = json.loads(result["attempt"].pop("excluded_counts_json"))
        return result

    def get_current_role_profile(self, role_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT v.* FROM role_profile_current c
                   JOIN role_profile_versions v ON v.id = c.version_id WHERE c.role_id = ?""",
                (role_id,),
            ).fetchone()
        if not row:
            return None
        result = dict(row)
        result["analysis"] = json.loads(result.pop("analysis_json"))
        return result

    def create_role_report(self, *, role_id: str, mode: str) -> dict | None:
        """Create an independent snapshot document/report for the selected immutable profile."""

        if mode not in {"mock", "live"}:
            raise ValueError("invalid report mode")
        report_id = uuid4().hex
        document_id = uuid4().hex
        created_at = _utc_now()
        with self._connect() as connection:
            row = connection.execute(
                """SELECT v.* FROM role_profile_current c
                   JOIN role_profile_versions v ON v.id = c.version_id WHERE c.role_id = ?""",
                (role_id,),
            ).fetchone()
            if row is None:
                return None
            version = dict(row)
            updated_at = datetime.fromisoformat(version["created_at"])
            if updated_at.tzinfo is None:
                updated_at = updated_at.replace(tzinfo=UTC)
            if datetime.now(UTC) - updated_at.astimezone(UTC) > timedelta(days=30):
                raise ValueError("该岗位画像超过 30 天未成功更新，已暂停新分析。")
            content = version["snapshot_content"]
            analysis = JobRequirements.model_validate(json.loads(version["analysis_json"]))
            filename = f"{role_id}_{version['id'][:8]}_role_snapshot.txt"
            connection.execute(
                """INSERT INTO documents
                   (id, kind, source_name, mime_type, size_bytes, char_count, content, created_at)
                   VALUES (?, 'job_description', ?, 'text/plain', ?, ?, ?, ?)""",
                (document_id, filename, len(content.encode("utf-8")), len(content), content, created_at),
            )
            connection.execute(
                """INSERT INTO reports
                   (id, job_document_id, role_title, summary, requirement_count, analysis_json,
                    created_at, mode, model_name, task_id, role_id, profile_version_id,
                    generation_method, user_edited)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, 'role_rules_v1', 0)""",
                (
                    report_id, document_id, analysis.role_title, analysis.summary,
                    len(analysis.requirements), analysis.model_dump_json(), created_at, mode,
                    role_id, version["id"],
                ),
            )
            skills = connection.execute(
                """SELECT skill_id, skill_name, typical_quote FROM role_profile_skills
                   WHERE version_id = ? AND is_requirement = 1 ORDER BY position""",
                (version["id"],),
            ).fetchall()
            skill_by_name = {item["skill_name"]: item for item in skills}
            for position, requirement in enumerate(analysis.requirements):
                skill = skill_by_name.get(requirement.name)
                if skill is None:
                    continue
                connection.execute(
                    """INSERT INTO report_skill_links
                       (report_id, position, skill_id, requirement_name, source_quote, user_edited)
                       VALUES (?, ?, ?, ?, ?, 0)""",
                    (report_id, position, skill["skill_id"], requirement.name, requirement.source_quote),
                )
        return self.get_report(report_id, include_analysis=True)

    def get_report_role_evidence(self, report_id: str) -> list[dict]:
        with self._connect() as connection:
            report = connection.execute(
                "SELECT profile_version_id FROM reports WHERE id = ? AND profile_version_id IS NOT NULL",
                (report_id,),
            ).fetchone()
            if report is None:
                return []
            links = connection.execute(
                """SELECT position, skill_id, requirement_name, source_quote, user_edited
                   FROM report_skill_links WHERE report_id = ? ORDER BY position""",
                (report_id,),
            ).fetchall()
            output = []
            for link in links:
                skill = connection.execute(
                    """SELECT skill_name, category, mention_job_count, company_count,
                       required_job_count, preferred_job_count, optional_job_count, alternative_job_count,
                       company_intro_job_count, typical_quote, is_requirement
                       FROM role_profile_skills WHERE version_id = ? AND skill_id = ?""",
                    (report["profile_version_id"], link["skill_id"]),
                ).fetchone()
                if skill is None:
                    continue
                evidence = connection.execute(
                    """SELECT j.company, j.title, j.canonical_url AS source_url, j.published_at,
                       e.evidence_kind AS kind, e.relation, e.quote, e.included_in_window
                       FROM role_profile_evidence e JOIN role_profile_jobs j
                         ON j.version_id = e.version_id AND j.source_job_record_id = e.source_job_record_id
                       WHERE e.version_id = ? AND e.skill_id = ?
                       ORDER BY e.included_in_window DESC, j.company COLLATE NOCASE, j.source_job_id""",
                    (report["profile_version_id"], link["skill_id"]),
                ).fetchall()
                output.append(
                    {
                        **dict(link),
                        **dict(skill),
                        "sample_count": connection.execute(
                            "SELECT sample_count FROM role_profile_versions WHERE id = ?",
                            (report["profile_version_id"],),
                        ).fetchone()["sample_count"],
                        "evidence": [dict(row) for row in evidence],
                    }
                )
            company_only = connection.execute(
                """SELECT skill_id, skill_name, category, mention_job_count, company_count,
                   required_job_count, preferred_job_count, optional_job_count, alternative_job_count,
                   company_intro_job_count, typical_quote
                   FROM role_profile_skills WHERE version_id = ? AND is_requirement = 0
                   ORDER BY position""",
                (report["profile_version_id"],),
            ).fetchall()
            for skill in company_only:
                evidence = connection.execute(
                    """SELECT j.company, j.title, j.canonical_url AS source_url, j.published_at,
                       e.evidence_kind AS kind, e.relation, e.quote, e.included_in_window
                       FROM role_profile_evidence e JOIN role_profile_jobs j
                         ON j.version_id = e.version_id AND j.source_job_record_id = e.source_job_record_id
                       WHERE e.version_id = ? AND e.skill_id = ?
                       ORDER BY e.included_in_window DESC, j.company COLLATE NOCASE, j.source_job_id""",
                    (report["profile_version_id"], skill["skill_id"]),
                ).fetchall()
                output.append(
                    {
                        "position": -1,
                        "skill_id": skill["skill_id"],
                        "requirement_name": skill["skill_name"],
                        "source_quote": skill["typical_quote"] or (evidence[0]["quote"] if evidence else ""),
                        "user_edited": False,
                        "is_requirement": False,
                        **dict(skill),
                        "sample_count": connection.execute(
                            "SELECT sample_count FROM role_profile_versions WHERE id = ?",
                            (report["profile_version_id"],),
                        ).fetchone()["sample_count"],
                        "evidence": [dict(row) for row in evidence],
                    }
                )
        return output

    def get_profile_source_evidence(self, report_id: str) -> dict | None:
        with self._connect() as connection:
            row = connection.execute(
                """SELECT r.role_id, r.profile_version_id, v.created_at, v.sample_count,
                   v.unknown_date_count, v.company_count
                   FROM reports r JOIN role_profile_versions v ON v.id = r.profile_version_id
                   WHERE r.id = ?""",
                (report_id,),
            ).fetchone()
        return dict(row) if row else None
