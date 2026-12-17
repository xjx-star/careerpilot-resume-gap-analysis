"""Exercise a real local HTTP server; pass --live for one paid model request.

All generated artifacts go to runtime/. The user's regular database is not used.
"""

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


def wait_ready(process: subprocess.Popen, client: httpx.Client) -> None:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        if process.poll() is not None:
            raise RuntimeError("API process exited before startup; see runtime smoke log")
        try:
            if client.get("/health", timeout=1).status_code == 200:
                return
        except httpx.TransportError:
            pass
        time.sleep(0.1)
    raise RuntimeError("API startup timed out")


def start_server(port: int, database: Path, log):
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
    if args.live:
        config = LiveModelConfig.from_env(load_configuration())
        if config.endpoint != "https://api.deepseek.com/chat/completions":
            raise RuntimeError("This smoke check expects the configured official DeepSeek endpoint")
        print("Live smoke model: " + config.model_name, flush=True)

    folder = PROJECT_ROOT / "runtime" / ("review-" + uuid4().hex[:12])
    folder.mkdir(parents=True)
    database = folder / "smoke.db"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    with (
        (folder / "server.log").open("w", encoding="utf-8") as log,
        httpx.Client(
            base_url=f"http://127.0.0.1:{port}",
            timeout=90,
            trust_env=False,
        ) as client,
    ):
        process = start_server(port, database, log)
        try:
            wait_ready(process, client)
            assert client.get("/openapi.json").status_code == 200
            sample = (PROJECT_ROOT / "data/samples/jd_backend_sample.md").read_bytes()
            upload = client.post(
                "/documents",
                data={"kind": "job_description"},
                files={"file": ("job.md", sample, "text/markdown")},
            )
            upload.raise_for_status()
            document_id = upload.json()["id"]
            mode = "live" if args.live else "mock"
            print(f"Upload passed; generating {mode} report...", flush=True)
            response = client.post("/reports", json={"job_document_id": document_id, "mode": mode})
            if response.status_code != 201:
                print("Report failed: " + response.text, flush=True)
            response.raise_for_status()
            report_id = response.json()["id"]
            detail = client.get("/reports/" + report_id)
            detail.raise_for_status()
            report = detail.json()
            assert report["mode"] == mode
            original = sample.decode("utf-8")
            assert all(
                item["source_quote"] in original for item in report["analysis"]["requirements"]
            )
            (folder / "report.json").write_text(
                json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            resume_sample = (PROJECT_ROOT / "data/samples/resume_sample.md").read_bytes()
            resume_upload = client.post(
                "/documents",
                data={"kind": "resume"},
                files={"file": ("resume.md", resume_sample, "text/markdown")},
            )
            resume_upload.raise_for_status()
            gap_response = client.post(
                "/gap-reports",
                json={
                    "job_report_id": report_id,
                    "resume_document_id": resume_upload.json()["id"],
                    "mode": mode,
                },
            )
            if gap_response.status_code != 201:
                print("Gap report failed: " + gap_response.text, flush=True)
            gap_response.raise_for_status()
            gap_report_id = gap_response.json()["id"]
            gap_detail = client.get("/gap-reports/" + gap_report_id)
            gap_detail.raise_for_status()
            gap_report = gap_detail.json()
            assert gap_report["mode"] == mode
            assert all(
                item["requirement_quote"] in original
                and (
                    item["evidence_quote"] is None
                    or item["evidence_quote"] in resume_sample.decode("utf-8")
                )
                for item in gap_report["analysis"]["items"]
            )
            (folder / "gap_report.json").write_text(
                json.dumps(gap_report, ensure_ascii=False, indent=2), encoding="utf-8"
            )
        finally:
            stop_server(process)

        # A fresh server and fresh DB connections must see the same saved report.
        process = start_server(port, database, log)
        try:
            wait_ready(process, client)
            assert client.get("/reports/" + report_id).json() == report
            assert client.get("/gap-reports/" + gap_report_id).json() == gap_report
            assert len(client.get("/reports").json()) == 1
            assert len(client.get("/gap-reports").json()) == 1
            assert len(client.get("/documents").json()) == 2
        finally:
            stop_server(process)
    print(
        json.dumps(
            {
                "status": "passed",
                "mode": mode,
                "model_name": report["model_name"],
                "requirements": report["requirement_count"],
                "gap_items": gap_report["item_count"],
                "restart_persistence": True,
                "artifact_directory": str(folder),
            },
            ensure_ascii=False,
        ),
        flush=True,
    )


if __name__ == "__main__":
    main()
