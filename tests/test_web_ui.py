from pathlib import Path

from fastapi.testclient import TestClient

from careerpilot.app import create_app
from careerpilot.storage import SQLiteRepository


def test_web_ui_is_served_without_exposing_configuration(tmp_path: Path) -> None:
    repository = SQLiteRepository(tmp_path / "web-test.sqlite3")
    with TestClient(create_app(repository, env_file=tmp_path / "no-secrets.env")) as client:
        response = client.get("/")
        assert response.status_code == 200
        assert "CareerPilot" in response.text
        assert "MODEL_API_KEY" not in response.text

        script = client.get("/static/app.js")
        assert script.status_code == 200
        assert "/gap-reports" in script.text
        assert "/tasks" in script.text
        assert "cancel-task" in script.text
        assert "retry-task" in script.text
        assert '$("#cancel-task").hidden = true' in script.text
        assert "restoreActiveTask" in script.text
        assert "15 * 60 * 1000" in script.text
        assert "cleanupUploadedDocuments" in script.text
        analysis_page = client.get("/analyze")
        assert analysis_page.status_code == 200
        assert "add-requirement" in analysis_page.text
        assert "按岗位名称分析" in analysis_page.text
        assert "role-select" in analysis_page.text
        assert "review-remove" in script.text
        assert "legacy-warning" in analysis_page.text
        assert "export-report" in script.text
        assert "disableLiveMode" in script.text
        assert "取消请求失败" in script.text
        assert "关键要求" in script.text
        assert "待确认" in script.text
        assert "其他任务仍会在后台继续执行" in script.text
