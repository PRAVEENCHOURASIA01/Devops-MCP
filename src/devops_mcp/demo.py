import json
import shutil
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

import anyio
from mcp import Client, StdioServerParameters
from mcp.types import CallToolResult, TextContent, TextResourceContents

from devops_mcp.errors import DevOpsMCPError, ErrorCode
from devops_mcp.services.process import ProcessRunner

SAMPLE_PROJECT_DIR = Path(__file__).resolve().parents[2] / "examples" / "sample_project"
REGRESSION_FILE = "src/textstats/core.py"
REGRESSION_ORIGINAL = "return counts.most_common(n)"
REGRESSION_BROKEN = "return counts.most_common(n - 1)"
PLACEHOLDER_ENV_LINE = "DEMO_API_KEY=not-a-real-secret"
GIT_IDENTITY = (
    "-c",
    "user.name=DevOps MCP Demo",
    "-c",
    "user.email=demo@example.invalid",
    "-c",
    "commit.gpgsign=false",
)
DEMO_COMMITS = (
    ("Initial project scaffold", ("README.md", "pyproject.toml", ".gitignore"), "2026-01-05T09:00"),
    ("Add text statistics functions with tests", ("src", "tests"), "2026-01-06T09:00"),
)
EXPECTED_COUNTS = {"tools": 10, "resources": 3, "prompts": 2}
COPY_IGNORED_PATTERNS = (
    "__pycache__",
    "*.pyc",
    ".*_cache",
    ".venv",
    ".DS_Store",
    "Thumbs.db",
    ".env",
)


class DemoReport:
    def __init__(self, write: Callable[[str], None]) -> None:
        self.write = write
        self.checks = 0
        self.failures: list[str] = []

    def section(self, title: str) -> None:
        self.write(f"\n== {title} ==")

    def line(self, text: str) -> None:
        self.write(f"   {text}".rstrip())

    def check(self, condition: bool, description: str) -> None:
        self.checks += 1
        self.write(f"   [{'ok' if condition else 'UNEXPECTED'}] {description}")
        if not condition:
            self.failures.append(description)


def run_demo_git(project: Path, arguments: list[str], date: str | None = None) -> None:
    runner = ProcessRunner(Path(sys.executable))
    overrides = {"GIT_AUTHOR_DATE": date, "GIT_COMMITTER_DATE": date} if date else None
    result = runner.run(
        "git",
        [*GIT_IDENTITY, *arguments],
        cwd=project,
        timeout_seconds=30,
        capture_limit_bytes=100_000,
        environment_overrides=overrides,
    )
    if result.exit_code != 0:
        raise DevOpsMCPError(
            ErrorCode.GIT_COMMAND_FAILED,
            f"git {arguments[0]} failed while preparing the demo: {result.stderr.text[:200]}",
        )


def inject_regression(project: Path) -> None:
    target = project / REGRESSION_FILE
    source = target.read_text()
    if source.count(REGRESSION_ORIGINAL) != 1:
        raise RuntimeError(f"{REGRESSION_FILE} no longer contains the line the demo modifies")
    target.write_text(source.replace(REGRESSION_ORIGINAL, REGRESSION_BROKEN))


def prepare_workspace(parent: Path) -> Path:
    """Copy the sample, give it a deterministic Git history, then add an uncommitted bug."""
    if not SAMPLE_PROJECT_DIR.is_dir():
        raise DevOpsMCPError(
            ErrorCode.PATH_NOT_FOUND,
            "The bundled sample project was not found. Run the demo from a source checkout.",
        )
    project = parent / "sample_project"
    ignored = shutil.ignore_patterns(*COPY_IGNORED_PATTERNS)
    shutil.copytree(SAMPLE_PROJECT_DIR, project, ignore=ignored)
    (project / ".env").write_text(f"{PLACEHOLDER_ENV_LINE}\n")
    run_demo_git(project, ["init", "-q", "-b", "main"])
    for message, paths, date in DEMO_COMMITS:
        run_demo_git(project, ["add", "--", *paths])
        run_demo_git(project, ["commit", "-q", "-m", message], f"{date}:00+00:00")
    inject_regression(project)
    return project


def structured(result: CallToolResult) -> dict[str, Any]:
    return result.structured_content or {}


def first_text(result: CallToolResult) -> str:
    block = result.content[0] if result.content else None
    return block.text if isinstance(block, TextContent) else ""


async def show_discovery(client: Client, report: DemoReport) -> None:
    report.section("1. Connect over stdio and discover capabilities")
    info = client.server_info
    report.line(f"Server: {info.name} {info.version}" if info else "Server: no server info")
    found = {
        "tools": [tool.name for tool in (await client.list_tools()).tools],
        "resources": [str(item.uri) for item in (await client.list_resources()).resources],
        "prompts": [prompt.name for prompt in (await client.list_prompts()).prompts],
    }
    for kind, names in found.items():
        report.line(f"{kind.capitalize()} ({len(names)}): {', '.join(names)}")
    counts = {kind: len(names) for kind, names in found.items()}
    report.check(counts == EXPECTED_COUNTS, "10 tools, 3 resources and 2 prompts discovered")


async def show_project(client: Client, report: DemoReport) -> None:
    report.section("2. inspect_project")
    overview = structured(await client.call_tool("inspect_project", {}))
    languages = ", ".join(f"{s['language']} ({s['file_count']})" for s in overview["languages"])
    report.line(f"{overview['file_count']} files, {overview['directory_count']} directories")
    report.line(f"Languages: {languages}")
    report.line(f"Skipped directories: {', '.join(overview['skipped_excluded_dirs'])}")


async def show_git(client: Client, report: DemoReport) -> None:
    report.section("3. get_git_status")
    status = structured(await client.call_tool("get_git_status", {}))
    report.line(f"Branch: {status['branch']}  Modified: {status['modified']}")
    report.check(status["modified"] == [REGRESSION_FILE], "the uncommitted change is detected")
    report.section("4. get_recent_commits")
    history = structured(await client.call_tool("get_recent_commits", {"limit": 5}))
    for commit in history["commits"]:
        report.line(f"{commit['short_hash']} {commit['authored_at'][:10]} {commit['subject']}")
    report.section("5. inspect_git_diff")
    diff = structured(await client.call_tool("inspect_git_diff", {}))
    for line in diff["diff"].splitlines():
        if line.startswith(("+", "-")) and not line.startswith(("+++", "---")):
            report.line(line)
    report.check(REGRESSION_BROKEN in diff["diff"], "the diff shows the injected bug")


async def show_tests(client: Client, report: DemoReport) -> None:
    report.section("6. run_project_tests (executes the sample's pytest suite)")
    result = await client.call_tool("run_project_tests", {"timeout_seconds": 60})
    if result.is_error:
        report.line(first_text(result))
        report.check(
            False, "pytest ran (run `uv sync` so the dev group, including pytest, is present)"
        )
        return
    run = structured(result)
    report.line(f"Status: {run['status']}  Summary: {run['summary_line']}")
    for line in run["stdout"].splitlines():
        if line.startswith("FAILED"):
            report.line(line)
    report.check(run["status"] == "failed", "the regression makes a test fail")


async def show_analysis(client: Client, report: DemoReport) -> None:
    report.section("7. inspect_dependencies")
    dependencies = structured(await client.call_tool("inspect_dependencies", {}))
    for dependency in dependencies["dependencies"]:
        specifier = dependency["specifier"] or ""
        report.line(f"{dependency['name']}{specifier}  ({dependency['group']})")
    report.section("8. analyze_project_quality")
    quality = structured(await client.call_tool("analyze_project_quality", {}))
    for finding in quality["findings"]:
        report.line(f"[{finding['severity']}] {finding['title']}")
    report.line(f"Passed checks: {len(quality['passed_checks'])}")


async def show_security(client: Client, report: DemoReport) -> None:
    report.section("9. Security boundaries")
    escape = await client.call_tool("read_project_file", {"path": "../../../etc/passwd"})
    report.line(first_text(escape))
    report.check(escape.is_error and "PATH_OUTSIDE_ROOT" in first_text(escape), "traversal refused")
    secret = await client.call_tool("read_project_file", {"path": ".ENV"})
    report.line(first_text(secret))
    report.check(secret.is_error and "PATH_BLOCKED" in first_text(secret), ".env refused")
    search = structured(await client.call_tool("search_codebase", {"query": "not-a-real-secret"}))
    report.check(search["matches"] == [], "secret value is not returned by search")


async def show_resource_and_prompt(client: Client, report: DemoReport) -> None:
    report.section("10. Resource project://health")
    contents = (await client.read_resource("project://health")).contents[0]
    health = json.loads(contents.text) if isinstance(contents, TextResourceContents) else {}
    report.check(bool(health.get("observed_facts")), "health resource returns observed facts")
    for fact in health.get("observed_facts", []):
        report.line(f"fact: {fact}")
    for recommendation in health.get("recommendations", [])[:3]:
        report.line(f"recommendation ({recommendation['based_on']}): {recommendation['text']}")
    report.section("11. Prompt investigate_failing_tests")
    prompt = await client.get_prompt("investigate_failing_tests", {"test_path": "tests"})
    content = prompt.messages[0].content
    text = content.text if isinstance(content, TextContent) else ""
    for line in text.splitlines()[:4]:
        report.line(line)
    report.check("run_project_tests" in text, "prompt renders with tool guidance")


async def run_session(project: Path, report: DemoReport) -> None:
    parameters = StdioServerParameters(
        command=sys.executable,
        args=["-m", "devops_mcp", "serve", "--project-root", str(project), "--log-level", "ERROR"],
    )
    async with Client(parameters) as client:
        await show_discovery(client, report)
        await show_project(client, report)
        await show_git(client, report)
        await show_tests(client, report)
        await show_analysis(client, report)
        await show_security(client, report)
        await show_resource_and_prompt(client, report)


def run_demo(keep: bool = False, write: Callable[[str], None] = print) -> int:
    """Run a scripted MCP session against a disposable copy of the sample project."""
    report = DemoReport(write)
    workspace = Path(tempfile.mkdtemp(prefix="devops-mcp-demo-"))
    try:
        project = prepare_workspace(workspace)
        write(f"Demo project: {project}")
        write("Starting `devops-mcp serve` as a subprocess and talking to it over MCP stdio.")
        anyio.run(run_session, project, report)
    except DevOpsMCPError as error:
        write(f"Demo setup failed: {error}")
        return 2
    finally:
        if not keep:
            shutil.rmtree(workspace)
    write("")
    if report.failures:
        write(f"Demo finished with {len(report.failures)} unexpected result(s).")
        return 1
    write(f"Demo finished: all {report.checks} checks behaved as expected.")
    if keep:
        write(f"The project was kept at {project}")
        write(f"Connect a client to it with: devops-mcp client-config --project-root {project}")
    return 0
