"""Safe offline import and opt-in refresh commands for role-profile data."""

from __future__ import annotations

import argparse
import json
import math
import re
import sys
import time
from pathlib import Path
from typing import Any

from .config import PROJECT_ROOT
from .role_profiles import (
    LEVER_RESEARCH_BOARDS,
    ROLE_CATALOG,
    build_role_profile,
    fetch_lever_board,
    make_snapshot_and_requirements,
    normalize_jsonl_record,
    profile_failure_reason,
)
from .storage import SQLiteRepository

DEFAULT_SOURCES_PATH = PROJECT_ROOT / "runtime" / "role_sources.json"


def _bounded_float(value: Any, *, default: float, minimum: float, maximum: float) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(parsed):
        return default
    return min(max(parsed, minimum), maximum)


def _load_source_policies(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    payload = json.loads(path.read_text(encoding="utf-8"))
    sources = payload.get("sources") if isinstance(payload, dict) else None
    if not isinstance(sources, list):
        raise ValueError("source config must contain a sources list")
    result = []
    seen: set[str] = set()
    lever_source_seen = False
    for source in sources:
        if not isinstance(source, dict):
            raise ValueError("each source config must be an object")
        source_id = source.get("source_id")
        if not isinstance(source_id, str) or not re.fullmatch(r"[a-z0-9_-]{2,60}", source_id):
            raise ValueError("source_id must contain only lowercase letters, digits, _ or -")
        if source_id in seen:
            raise ValueError(f"duplicate source_id: {source_id}")
        seen.add(source_id)
        for flag in (
            "enabled",
            "automatic_collection_allowed",
            "excerpt_display_allowed",
            "import_allowed",
        ):
            if flag in source and not isinstance(source[flag], bool):
                raise ValueError(f"{source_id}.{flag} must be a JSON boolean")
        if source.get("type") == "lever":
            if lever_source_seen:
                raise ValueError("configure Lever under one source_id so its request rate is shared")
            lever_source_seen = True
            configured = source.get("boards", [])
            if not isinstance(configured, list) or not configured:
                raise ValueError(f"Lever source {source_id} must contain a boards allowlist")
            if any(not isinstance(board, str) or board not in LEVER_RESEARCH_BOARDS for board in configured):
                raise ValueError(f"Lever source {source_id} includes a board outside the preconfigured allowlist")
            if len(configured) != len(set(configured)):
                raise ValueError(f"Lever source {source_id} contains duplicate boards")
            source = {
                **source,
                "job_host": "jobs.lever.co",
                "api_host": "api.lever.co",
                "boards": configured,
            }
        elif source.get("type") != "jsonl":
            raise ValueError(f"unsupported source type for {source_id}")
        result.append(source)
    return result


def _selected_roles(role_id: str | None, all_roles: bool) -> list[str]:
    if role_id:
        return [role_id]
    if all_roles or not role_id:
        return [role.id for role in ROLE_CATALOG]
    return []


def _publish_for_roles(repo: SQLiteRepository, role_ids: list[str]) -> list[dict]:
    results = []
    jobs = repo.list_role_source_jobs()
    for role_id in role_ids:
        try:
            profile = build_role_profile(role_id, jobs)
            reason = profile_failure_reason(profile)
            if reason:
                attempt = repo.record_role_refresh_attempt(
                    role_id=role_id,
                    attempt_status="insufficient",
                    sample_count=profile["sample_count"],
                    unknown_date_count=profile["unknown_date_count"],
                    company_count=profile["company_count"],
                    reason=reason,
                    excluded_counts=profile["excluded_counts"],
                )
                results.append({"role_id": role_id, "status": "insufficient", "reason": reason, "attempted_at": attempt["attempted_at"]})
                continue
            snapshot, analysis, _ = make_snapshot_and_requirements(profile)
            status = repo.publish_role_profile(profile=profile, snapshot_content=snapshot, analysis=analysis)
            results.append({"role_id": role_id, "status": "published", "version": status["version"]})
        except (ValueError, KeyError) as exc:
            attempt = repo.record_role_refresh_attempt(
                role_id=role_id,
                attempt_status="failed",
                reason=str(exc),
            )
            results.append({"role_id": role_id, "status": "failed", "reason": str(exc), "attempted_at": attempt["attempted_at"]})
    return results


def _print_results(results: list[dict]) -> None:
    print(json.dumps(results, ensure_ascii=False, indent=2, default=str))


def import_jsonl(repo: SQLiteRepository, path: Path, sources: list[dict[str, Any]]) -> tuple[dict, list[dict]]:
    policies = {item["source_id"]: item for item in sources}
    normalized = []
    rejected = []
    with path.open("r", encoding="utf-8") as handle:
        for line_number, line in enumerate(handle, 1):
            if not line.strip():
                continue
            try:
                payload = json.loads(line)
                policy = policies.get(payload.get("source_id")) if isinstance(payload, dict) else None
                if policy is None:
                    raise ValueError("source_id 未在来源白名单中配置。")
                normalized.append(normalize_jsonl_record(payload, policy))
            except (ValueError, TypeError, json.JSONDecodeError) as exc:
                rejected.append({"line": line_number, "reason": str(exc)})
    counts = repo.ingest_role_source_jobs(normalized)
    counts["rejected"] = len(rejected)
    return counts, rejected


def collect_from_config(sources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    records = []
    enabled_source_count = 0
    for source in sources:
        if source.get("type") != "lever" or source.get("enabled") is not True:
            continue
        enabled_source_count += 1
        if source.get("automatic_collection_allowed") is not True:
            continue
        if source.get("excerpt_display_allowed") is not True:
            continue
        if not source.get("permission_reference"):
            continue
        boards = tuple(source["boards"])
        interval = _bounded_float(
            source.get("minimum_interval_seconds", 1.1), default=1.1, minimum=1.0, maximum=120.0
        )
        last_board_fetch = 0.0
        for board in boards:
            if last_board_fetch:
                time.sleep(max(0.0, interval - (time.monotonic() - last_board_fetch)))
            board_records = fetch_lever_board(
                board,
                approved_boards=boards,
                timeout_seconds=_bounded_float(
                    source.get("timeout_seconds", 8), default=8.0, minimum=1.0, maximum=15.0
                ),
                max_response_bytes=min(max(int(source.get("max_response_bytes", 2_097_152)), 1), 2_097_152),
                minimum_interval_seconds=interval,
            )
            last_board_fetch = time.monotonic()
            records.extend({**item, "source_id": source["source_id"]} for item in board_records)
    if not records:
        if enabled_source_count:
            raise ValueError("没有来源同时确认自动采集和原句展示许可；未发出网络请求。")
        raise ValueError("runtime/role_sources.json 中没有启用的免费公开来源；未发出网络请求。")
    return records


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Import or refresh real job data for preset role profiles")
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect = subparsers.add_parser("collect", help="fetch preconfigured public sources and refresh profiles")
    collect.add_argument("--role-id", choices=[item.id for item in ROLE_CATALOG])
    collect.add_argument("--all", action="store_true", help="refresh all three preset roles")
    collect.add_argument("--sources", type=Path, default=DEFAULT_SOURCES_PATH)

    import_command = subparsers.add_parser("import", help="import approved local JSONL postings and refresh profiles")
    import_command.add_argument("file", type=Path)
    import_command.add_argument("--role-id", choices=[item.id for item in ROLE_CATALOG])
    import_command.add_argument("--all", action="store_true", help="refresh all three preset roles")
    import_command.add_argument("--sources", type=Path, default=DEFAULT_SOURCES_PATH)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    repo = SQLiteRepository.from_env()
    try:
        repo.initialize()
        sources = _load_source_policies(args.sources)
        role_ids = _selected_roles(args.role_id, args.all)
        if args.command == "import":
            counts, rejected = import_jsonl(repo, args.file, sources)
            print("导入统计：" + json.dumps(counts, ensure_ascii=False))
            if rejected:
                print("拒绝记录：" + json.dumps(rejected[:30], ensure_ascii=False))
            results = _publish_for_roles(repo, role_ids)
            _print_results(results)
            return 0 if not rejected else 2
        try:
            raw_records = collect_from_config(sources)
            policies = {source["source_id"]: source for source in sources}
            normalized = [
                normalize_jsonl_record(record, policies[record["source_id"]])
                for record in raw_records
            ]
            counts = repo.ingest_role_source_jobs(normalized)
            print("采集统计：" + json.dumps(counts, ensure_ascii=False))
        except (ValueError, OSError, json.JSONDecodeError) as exc:
            results = []
            for selected_role in role_ids:
                attempt = repo.record_role_refresh_attempt(
                    role_id=selected_role,
                    attempt_status="failed",
                    reason=str(exc),
                )
                results.append({"role_id": selected_role, "status": "failed", "attempted_at": attempt["attempted_at"], "reason": str(exc)})
            _print_results(results)
            return 2
        _print_results(_publish_for_roles(repo, role_ids))
        return 0
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        print(f"岗位数据更新失败：{exc}", file=sys.stderr)
        return 2
    finally:
        repo.close()


if __name__ == "__main__":
    raise SystemExit(main())
