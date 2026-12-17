"""Exercise the durable background task flow through a real local HTTP server."""

from __future__ import annotations

import argparse
import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from uuid import uuid4

import httpx

from careerpilot.config import PROJECT_ROOT, load_configuration
from careerpilot.llm_client import LiveModelConfig


def wait_ready(client: httpx.Client, process: subprocess.Popen) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("API process exited before startup")
        try:
            if client.get("/health", timeout=1).status_code == 200:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.1)
    raise RuntimeError("API startup timed out")


def start_server(port: int, database: Path, log) -> subprocess.Popen:
    return subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "careerpilot.app:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--no-access-log",
        ],
        cwd=PROJECT_ROOT,
        env={**os.environ, "DATABASE_URL": "sqlite:///" + database.as_posix()},
        stdout=log,
        stderr=log,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )


def stop_server(process: subprocess.Popen) -> None:
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    mode = "live" if args.live else "mock"
    if args.live:
        config = LiveModelConfig.from_env(load_configuration())
        print("Live smoke model: " + config.model_name, flush=True)

    folder = PROJECT_ROOT / "runtime" / ("task-smoke-" + uuid4().hex[:12])
    folder.mkdir(parents=True)
    database = folder / "task-smoke.db"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]

    with (
        (folder / "server.log").open("w", encoding="utf-8") as log,
        httpx.Client(
            base_url=f"http://127.0.0.1:{port}", timeout=90, trust_env=False
        ) as client,
    ):
        process = start_server(port, database, log)
        try:
            wait_ready(client, process)
            job_bytes = (PROJECT_ROOT / "data/samples/jd_backend_sample.md").read_bytes()
            resume_bytes = (PROJECT_ROOT / "data/samples/resume_sample.md").read_bytes()
            job = client.post(
                "/documents",
                data={"kind": "job_description"},
                files={"file": ("job.md", job_bytes, "text/markdown")},
            )
            job.raise_for_status()
            resume = client.post(
                "/documents",
                data={"kind": "resume"},
                files={"file": ("resume.md", resume_bytes, "text/markdown")},
            )
            resume.raise_for_status()
            task_response = client.post(
                "/tasks",
                json={
                    "job_document_id": job.json()["id"],
                    "resume_document_id": resume.json()["id"],
                    "mode": mode,
                },
            )
            task_response.raise_for_status()
            task_id = task_response.json()["id"]
            for _ in range(200):
                task = client.get(f"/tasks/{task_id}")
                task.raise_for_status()
                body = task.json()
                if body["status"] in {"succeeded", "failed", "cancelled"}:
                    break
                time.sleep(0.05)
            else:
                raise RuntimeError("task did not finish in time")
            if body["status"] != "succeeded":
                raise RuntimeError("task failed: " + str(body.get("error_message")))
            events = client.get(f"/tasks/{task_id}/events")
            events.raise_for_status()
            event_types = [event["event_type"] for event in events.json()]
            assert "step_checkpointed" in event_types
            assert event_types[-1] == "task_succeeded"
            gap = client.get("/gap-reports/" + body["result_gap_report_id"])
            gap.raise_for_status()
            result = gap.json()
        finally:
            stop_server(process)

        process = start_server(port, database, log)
        try:
            wait_ready(client, process)
            persisted = client.get("/tasks/" + task_id)
            persisted.raise_for_status()
            assert persisted.json()["status"] == "succeeded"
            assert client.get("/gap-reports/" + body["result_gap_report_id"]).status_code == 200
        finally:
            stop_server(process)

    print(
        json.dumps(
            {
                "status": "passed",
                "mode": mode,
                "task_status": body["status"],
                "events": len(event_types),
                "gap_items": result["item_count"],
                "restart_persistence": True,
                "artifact_directory": str(folder),
            },
            ensure_ascii=False,
        )
    )


if __name__ == "__main__":
    main()
