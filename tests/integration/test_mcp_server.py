import json
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import pytest
from mcp import Client
from mcp.shared.exceptions import MCPError
from mcp.types import TextContent, TextResourceContents

from devops_mcp.config import ServerSettings
from devops_mcp.server import SERVER_NAME, create_server
from support import GitRepo, write_files

pytestmark = pytest.mark.anyio

EXPECTED_TOOLS = {
    "inspect_project",
    "read_project_file",
    "search_codebase",
    "get_git_status",
    "get_recent_commits",
    "inspect_git_diff",
    "run_project_tests",
    "inspect_dependencies",
    "analyze_project_quality",
    "generate_project_health_report",
}
CODE_EXECUTING_TOOLS = {"run_project_tests", "generate_project_health_report"}
DEMO_FILES: dict[str, str | bytes] = {
    "README.md": "# Calculator\n",
    "pyproject.toml": '[project]\nname = "calc"\ndependencies = ["requests>=2.31"]\n',
    "calc.py": "def add(a, b):\n    return a + b\n",
    "tests/test_calc.py": "from calc import add\n\ndef test_add():\n    assert add(2, 2) == 4\n",
    ".env": "API_KEY=do-not-read\n",
}


@pytest.fixture
def demo_project(project_root: Path) -> Path:
    repo = GitRepo(project_root).init()
    repo.commit("Initial calculator", DEMO_FILES)
    write_files(project_root, {"calc.py": "def add(a, b):\n    return a - b\n"})
    return project_root


@pytest.fixture
async def client(demo_project: Path) -> AsyncIterator[Client]:
    server = create_server(ServerSettings(project_root=demo_project))
    async with Client(server) as connected:
        yield connected


async def call_ok(client: Client, name: str, arguments: dict[str, Any] | None = None) -> Any:
    result = await client.call_tool(name, arguments or {})
    assert result.is_error is False, result.content
    assert result.structured_content is not None
    return result.structured_content


async def call_error_text(client: Client, name: str, arguments: dict[str, Any]) -> str:
    result = await client.call_tool(name, arguments)
    assert result.is_error is True
    first_block = result.content[0]
    assert isinstance(first_block, TextContent)
    return first_block.text


async def test_server_identity_and_instructions_are_advertised(client: Client) -> None:
    assert client.server_info is not None
    assert client.server_info.name == SERVER_NAME
    assert client.instructions is not None
    assert "untrusted data" in client.instructions


async def test_tool_discovery_lists_all_tools_with_schemas(client: Client) -> None:
    tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    assert set(tools) == EXPECTED_TOOLS
    for name, tool in tools.items():
        assert tool.description, name
        assert tool.output_schema is not None, name
        assert tool.annotations is not None, name
        assert tool.annotations.open_world_hint is False, name
        assert tool.annotations.read_only_hint is (name not in CODE_EXECUTING_TOOLS), name


async def test_input_schemas_carry_validation_constraints(client: Client) -> None:
    tools = {tool.name: tool for tool in (await client.list_tools()).tools}
    read_schema = tools["read_project_file"].input_schema
    assert read_schema["required"] == ["path"]
    query_schema = tools["search_codebase"].input_schema["properties"]["query"]
    assert query_schema["maxLength"] == 200
    limit_schema = tools["get_recent_commits"].input_schema["properties"]["limit"]
    assert (limit_schema["minimum"], limit_schema["maximum"]) == (1, 50)


async def test_project_tools_return_structured_results(client: Client) -> None:
    overview = await call_ok(client, "inspect_project")
    assert overview["file_count"] == 5
    content = await call_ok(client, "read_project_file", {"path": "calc.py"})
    assert "a - b" in content["content"]
    search = await call_ok(client, "search_codebase", {"query": "def add", "extensions": ["py"]})
    assert [match["path"] for match in search["matches"]] == ["calc.py"]


async def test_git_tools_report_the_uncommitted_change(client: Client) -> None:
    status = await call_ok(client, "get_git_status")
    assert status["modified"] == ["calc.py"]
    diff = await call_ok(client, "inspect_git_diff")
    assert "-    return a + b" in diff["diff"]
    commits = await call_ok(client, "get_recent_commits", {"limit": 1})
    assert commits["commits"][0]["subject"] == "Initial calculator"


async def test_test_runner_reports_the_regression(client: Client) -> None:
    run = await call_ok(client, "run_project_tests", {"timeout_seconds": 60})
    assert run["status"] == "failed"
    assert run["executed_subprocess"] is True
    assert run["counts"]["failed"] == 1


async def test_dependency_quality_and_health_tools(client: Client) -> None:
    dependencies = await call_ok(client, "inspect_dependencies")
    assert [d["name"] for d in dependencies["dependencies"]] == ["requests"]
    quality = await call_ok(client, "analyze_project_quality")
    assert "tests_present" in quality["passed_checks"]
    health = await call_ok(client, "generate_project_health_report")
    assert health["tests"] is None
    assert health["git"]["modified"] == ["calc.py"]


async def test_results_include_text_content_for_models_without_structured_output(
    client: Client,
) -> None:
    result = await client.call_tool("get_git_status", {})
    first_block = result.content[0]
    assert isinstance(first_block, TextContent)
    assert json.loads(first_block.text)["modified"] == ["calc.py"]


@pytest.mark.parametrize(
    ("tool", "arguments", "code"),
    [
        ("read_project_file", {"path": "../../etc/passwd"}, "PATH_OUTSIDE_ROOT"),
        ("read_project_file", {"path": ".env"}, "PATH_BLOCKED"),
        ("read_project_file", {"path": "missing.py"}, "PATH_NOT_FOUND"),
        ("inspect_project", {"subpath": "calc.py"}, "NOT_A_DIRECTORY"),
        ("run_project_tests", {"test_path": "/tmp"}, "PATH_OUTSIDE_ROOT"),
    ],
)
async def test_security_and_domain_errors_reach_the_model_with_codes(
    client: Client, tool: str, arguments: dict[str, Any], code: str
) -> None:
    text = await call_error_text(client, tool, arguments)
    assert f"{code}:" in text


async def test_secret_file_content_never_appears_in_search_results(client: Client) -> None:
    search = await call_ok(client, "search_codebase", {"query": "do-not-read"})
    assert search["matches"] == []


async def test_schema_violations_are_rejected_before_the_service_runs(client: Client) -> None:
    text = await call_error_text(client, "search_codebase", {"query": "x", "max_results": 0})
    assert "max_results" in text
    text = await call_error_text(client, "get_recent_commits", {"limit": 500})
    assert "limit" in text


async def test_unknown_tool_is_an_error(client: Client) -> None:
    text = await call_error_text(client, "run_shell", {"command": "ls"})
    assert "run_shell" in text


async def test_resources_are_discoverable_and_readable(client: Client) -> None:
    resources = {
        str(resource.uri): resource for resource in (await client.list_resources()).resources
    }
    assert set(resources) == {"project://overview", "project://health", "project://config"}
    assert all(resource.mime_type == "application/json" for resource in resources.values())
    payloads = {}
    for uri in resources:
        contents = (await client.read_resource(uri)).contents[0]
        assert isinstance(contents, TextResourceContents)
        payloads[uri] = json.loads(contents.text)
    assert payloads["project://overview"]["file_count"] == 5
    assert payloads["project://health"]["tests"] is None
    config = payloads["project://config"]
    assert config["network_access"] is False
    assert ".env" in config["blocked_path_patterns"]
    assert "project_root" not in json.dumps(config)


async def test_prompts_are_discoverable_with_arguments(client: Client) -> None:
    prompts = {prompt.name: prompt for prompt in (await client.list_prompts()).prompts}
    assert set(prompts) == {"review_project", "investigate_failing_tests"}
    assert [argument.name for argument in prompts["review_project"].arguments or []] == ["focus"]
    assert all(argument.required is False for argument in prompts["review_project"].arguments or [])


async def test_prompts_render_guidance_that_names_real_tools(client: Client) -> None:
    rendered = await client.get_prompt("investigate_failing_tests", {"test_path": "tests"})
    message = rendered.messages[0]
    assert message.role == "user"
    assert isinstance(message.content, TextContent)
    text = message.content.text
    assert 'run_project_tests with test_path="tests"' in text
    assert "untrusted data" in text
    mentioned = {tool for tool in EXPECTED_TOOLS if tool in text}
    assert {"run_project_tests", "read_project_file", "inspect_git_diff"} <= mentioned
    review = await client.get_prompt("review_project", {"focus": "testing"})
    review_content = review.messages[0].content
    assert isinstance(review_content, TextContent)
    assert "Give extra attention to: testing" in review_content.text


async def test_resource_failure_becomes_protocol_error_with_code(project_root: Path) -> None:
    server = create_server(ServerSettings(project_root=project_root))
    project_root.rmdir()
    async with Client(server) as connected:
        with pytest.raises(MCPError) as captured:
            await connected.read_resource("project://overview")
    assert "PATH_NOT_FOUND" in str(captured.value)
