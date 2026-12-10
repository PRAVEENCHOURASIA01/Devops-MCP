import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest
from starlette.testclient import TestClient

from devops_mcp.ui.app import create_dashboard_app

PORT = 9917
LAUNCH_KEY = "dashboard-test-key"
BASE_URL = f"http://127.0.0.1:{PORT}"
HEADERS = {"x-dashboard-token": LAUNCH_KEY}
EXPECTED_TOOLS = {
    "inspect_project",
    "read_project_file",
    "search_codebase",
    "get_git_status",
    "get_recent_commits",
    "inspect_git_diff",
    "run_project_tests",
    "analyze_project_quality",
    "inspect_dependencies",
    "generate_project_health_report",
}


def open_dashboard(initial_project: str | None = None) -> TestClient:
    app = create_dashboard_app(port=PORT, initial_project=initial_project, token=LAUNCH_KEY)
    return TestClient(app, base_url=BASE_URL)


@pytest.fixture(scope="module")
def dashboard() -> Iterator[TestClient]:
    with open_dashboard() as client:
        yield client


def call(client: TestClient, kind: str, target: str, **arguments: Any) -> dict[str, Any]:
    payload = {"kind": kind, "target": target, "arguments": arguments}
    response = client.post("/api/call", headers=HEADERS, json=payload)
    assert response.status_code == 200
    body: dict[str, Any] = response.json()
    return body


def result_text(outcome: dict[str, Any]) -> str:
    return "\n".join(block["text"] for block in outcome["result"]["content"])


def test_index_embeds_the_launch_key_and_sets_security_headers(dashboard: TestClient) -> None:
    response = dashboard.get("/")
    assert response.status_code == 200
    assert f'content="{LAUNCH_KEY}"' in response.text
    assert "script-src 'self'" in response.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"


def test_static_assets_are_served(dashboard: TestClient) -> None:
    script = dashboard.get("/static/js/app.js")
    assert script.status_code == 200
    assert "javascript" in script.headers["content-type"]
    assert dashboard.get("/static/app.css").status_code == 200


@pytest.mark.parametrize(
    ("method", "path", "headers", "status"),
    [
        ("GET", "/", {"host": f"evil.example:{PORT}"}, 421),
        ("GET", "/api/state", {}, 403),
        ("GET", "/api/state", {"x-dashboard-token": "wrong"}, 403),
        ("GET", "/api/state", {**HEADERS, "origin": "http://evil.example"}, 403),
        ("POST", "/api/call", {**HEADERS, "content-type": "text/plain"}, 415),
    ],
)
def test_guard_rejects_requests_that_did_not_come_from_the_dashboard_page(
    dashboard: TestClient, method: str, path: str, headers: dict[str, str], status: int
) -> None:
    response = dashboard.request(method, path, headers=headers, content=b"{}")
    assert response.status_code == status
    assert "error" in response.json()


def test_state_describes_a_live_stdio_session_with_the_sample(dashboard: TestClient) -> None:
    state = dashboard.get("/api/state", headers=HEADERS).json()
    assert state["connected"] is True
    assert state["project"]["is_sample"] is True
    assert state["server"]["transport"] == "stdio"
    assert state["server"]["protocol_version"] == "2026-07-28"
    assert state["server"]["info"]["name"] == "devops-mcp"
    assert {tool["name"] for tool in state["tools"]} == EXPECTED_TOOLS
    assert len(state["resources"]) == 3
    assert len(state["prompts"]) == 2


def test_tool_call_returns_structured_result_and_its_wire_messages(
    dashboard: TestClient,
) -> None:
    outcome = call(dashboard, "tool", "get_recent_commits", limit=2)
    commits = outcome["result"]["structuredContent"]["commits"]
    assert [commit["short_hash"] for commit in commits] == ["2afef8f", "9933201"]
    assert outcome["error"] is None
    assert outcome["duration_ms"] >= 0
    wire = dashboard.get(f"/api/wire?after={outcome['wire_after']}", headers=HEADERS).json()
    sent = [m for m in wire["messages"] if m["direction"] == "client_to_server"]
    request = next(m for m in sent if m["payload"].get("method") == "tools/call")
    assert request["payload"]["params"]["name"] == "get_recent_commits"
    assert request["payload"]["params"]["arguments"] == {"limit": 2}
    replies = [m for m in wire["messages"] if m["direction"] == "server_to_client"]
    assert any(m["payload"].get("id") == request["payload"]["id"] for m in replies)


def test_refused_tool_call_is_reported_as_a_tool_error(dashboard: TestClient) -> None:
    outcome = call(dashboard, "tool", "read_project_file", path="../../../etc/passwd")
    assert outcome["result"]["isError"] is True
    assert "PATH_OUTSIDE_ROOT" in result_text(outcome)


def test_unknown_tool_is_reported_without_crashing(dashboard: TestClient) -> None:
    outcome = call(dashboard, "tool", "run_shell", command="ls")
    assert outcome["result"]["isError"] is True
    assert "Unknown tool" in result_text(outcome)


def test_resource_and_prompt_calls_go_through_mcp(dashboard: TestClient) -> None:
    resource = call(dashboard, "resource", "project://config")
    config = json.loads(resource["result"]["contents"][0]["text"])
    assert config["project_name"] == "sample_project"
    prompt = call(dashboard, "prompt", "investigate_failing_tests", test_path="tests")
    assert "run_project_tests" in prompt["result"]["messages"][0]["content"]["text"]


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "shell", "target": "ls"},
        {"kind": "tool", "target": "inspect_project", "extra": True},
        {"kind": "tool", "target": ""},
    ],
)
def test_malformed_call_requests_are_rejected(
    dashboard: TestClient, payload: dict[str, Any]
) -> None:
    response = dashboard.post("/api/call", headers=HEADERS, json=payload)
    assert response.status_code == 400
    assert response.json()["error"].startswith("Invalid request")


def test_project_request_needs_exactly_one_choice(dashboard: TestClient) -> None:
    both = dashboard.post("/api/project", headers=HEADERS, json={"path": "/tmp", "sample": True})
    neither = dashboard.post("/api/project", headers=HEADERS, json={})
    assert both.status_code == neither.status_code == 400


def test_client_config_rejects_unknown_clients(dashboard: TestClient) -> None:
    response = dashboard.get("/api/client-config?client=notepad", headers=HEADERS)
    assert response.status_code == 400


def test_switching_projects_reconnects_and_removes_the_old_sample(
    project_root: Path,
) -> None:
    with open_dashboard() as client:
        sample_root = Path(client.get("/api/state", headers=HEADERS).json()["project"]["root"])
        assert sample_root.is_dir()
        refused = client.post("/api/project", headers=HEADERS, json={"path": "/"})
        assert refused.status_code == 400
        assert "INVALID_CONFIGURATION" in refused.json()["error"]
        assert client.get("/api/state", headers=HEADERS).json()["connected"] is True
        opened = client.post("/api/project", headers=HEADERS, json={"path": str(project_root)})
        assert opened.status_code == 200
        assert opened.json()["project"] == {
            "root": str(project_root),
            "name": project_root.name,
            "is_sample": False,
        }
        assert not sample_root.parent.exists()
        config = client.get("/api/client-config?client=claude-desktop", headers=HEADERS).json()
        assert str(project_root) in config["config"]
        cleared = client.post("/api/wire/clear", headers=HEADERS, json={})
        assert cleared.json() == {"cleared": True}
        assert client.get("/api/wire?after=0", headers=HEADERS).json()["messages"] == []


def test_stopping_the_dashboard_deletes_the_sample_copy() -> None:
    with open_dashboard() as client:
        sample_root = Path(client.get("/api/state", headers=HEADERS).json()["project"]["root"])
        assert sample_root.is_dir()
    assert not sample_root.parent.exists()


def test_bad_initial_project_starts_disconnected_with_a_reason(tmp_path: Path) -> None:
    with open_dashboard(str(tmp_path / "missing")) as client:
        state = client.get("/api/state", headers=HEADERS).json()
        assert state["connected"] is False
        assert "INVALID_CONFIGURATION" in state["error"]
        response = client.post(
            "/api/call", headers=HEADERS, json={"kind": "tool", "target": "inspect_project"}
        )
        assert response.status_code == 400
