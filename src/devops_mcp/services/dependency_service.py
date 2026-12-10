import tomllib
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Literal

from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name

from devops_mcp.errors import DevOpsMCPError
from devops_mcp.models import Dependency, DependencyIssue, DependencyReport, DependencySource
from devops_mcp.services.context import ServiceContext
from devops_mcp.services.filesystem import load_text_file

DependencyFormat = Literal["pyproject", "requirements"]


class DependencyCollector:
    def __init__(self, source: str) -> None:
        self.source = source
        self.dependencies: list[Dependency] = []
        self.issues: list[DependencyIssue] = []

    def add_issue(self, location: str, problem: str) -> None:
        self.issues.append(DependencyIssue(source=self.source, location=location, problem=problem))

    def add_requirement(self, raw_requirement: object, group: str, location: str) -> None:
        if not isinstance(raw_requirement, str):
            self.add_issue(location, "expected a requirement string")
            return
        try:
            requirement = Requirement(raw_requirement)
        except InvalidRequirement as error:
            self.add_issue(location, f"invalid requirement {raw_requirement!r}: {error}")
            return
        specifier = str(requirement.specifier) or (
            f"@ {requirement.url}" if requirement.url else None
        )
        self.dependencies.append(
            Dependency(
                name=requirement.name,
                normalized_name=canonicalize_name(requirement.name),
                specifier=specifier,
                extras=sorted(requirement.extras),
                marker=str(requirement.marker) if requirement.marker else None,
                group=group,
                source=self.source,
            )
        )

    def add_requirement_list(self, value: object, group: str, location: str) -> None:
        if not isinstance(value, list):
            self.add_issue(location, "expected a list of requirement strings")
            return
        for index, item in enumerate(value):
            if isinstance(item, dict) and "include-group" in item:
                continue
            self.add_requirement(item, group, f"{location}[{index}]")

    def add_requirement_table(self, value: object, group_prefix: str, location: str) -> None:
        if not isinstance(value, dict):
            self.add_issue(location, "expected a table of requirement lists")
            return
        for name, requirements in value.items():
            self.add_requirement_list(requirements, f"{group_prefix}:{name}", f"{location}.{name}")


def parse_pyproject(text: str, collector: DependencyCollector) -> None:
    document: dict[str, Any] = tomllib.loads(text)
    project = document.get("project", {})
    if not isinstance(project, dict):
        collector.add_issue("project", "expected [project] to be a table")
        return
    if "dependencies" in project:
        collector.add_requirement_list(project["dependencies"], "main", "project.dependencies")
    if "optional-dependencies" in project:
        collector.add_requirement_table(
            project["optional-dependencies"], "optional", "project.optional-dependencies"
        )
    if "dependency-groups" in document:
        collector.add_requirement_table(document["dependency-groups"], "group", "dependency-groups")


def logical_lines(text: str) -> Iterator[tuple[int, str]]:
    buffered = ""
    start_line = 1
    for line_number, line in enumerate(text.splitlines(), start=1):
        if not buffered:
            start_line = line_number
        if line.endswith("\\"):
            buffered += line[:-1]
            continue
        yield start_line, buffered + line
        buffered = ""
    if buffered:
        yield start_line, buffered


def strip_requirement_comment(line: str) -> str:
    if line.lstrip().startswith("#"):
        return ""
    return line.split(" #", 1)[0].strip()


def requirements_group(file_name: str) -> str:
    stem = Path(file_name).stem.removeprefix("requirements").lstrip("-_")
    return stem or "main"


def parse_requirements(text: str, file_name: str, collector: DependencyCollector) -> None:
    group = requirements_group(file_name)
    for line_number, raw_line in logical_lines(text):
        line = strip_requirement_comment(raw_line)
        if not line:
            continue
        if line.startswith("-"):
            option = line.split()[0]
            collector.add_issue(f"line {line_number}", f"option {option!r} is not followed")
            continue
        requirement_text = line.split(" --", 1)[0].strip()
        collector.add_requirement(requirement_text, group, f"line {line_number}")


def discover_dependency_files(context: ServiceContext) -> list[tuple[str, DependencyFormat]]:
    root = context.guard.root
    candidates: list[tuple[str, DependencyFormat]] = []
    if context.guard.exists_inside("pyproject.toml"):
        candidates.append(("pyproject.toml", "pyproject"))
    requirement_paths = sorted(root.glob("requirements*.txt"))
    if context.guard.exists_inside("requirements"):
        requirement_paths += sorted((root / "requirements").glob("*.txt"))
    candidates += [(context.guard.relative(path), "requirements") for path in requirement_paths]
    return candidates


def inspect_dependencies(context: ServiceContext) -> DependencyReport:
    """Parse declared dependencies without installing or resolving anything."""
    sources: list[DependencySource] = []
    dependencies: list[Dependency] = []
    issues: list[DependencyIssue] = []
    for relative_path, file_format in discover_dependency_files(context):
        collector = DependencyCollector(relative_path)
        try:
            text = load_text_file(context, context.guard.resolve(relative_path))
        except DevOpsMCPError as error:
            sources.append(
                DependencySource(
                    path=relative_path, format=file_format, status="unreadable", error=str(error)
                )
            )
            continue
        try:
            if file_format == "pyproject":
                parse_pyproject(text, collector)
            else:
                parse_requirements(text, relative_path, collector)
        except tomllib.TOMLDecodeError as error:
            sources.append(
                DependencySource(
                    path=relative_path,
                    format=file_format,
                    status="malformed",
                    error=f"Invalid TOML: {error}",
                )
            )
            continue
        sources.append(DependencySource(path=relative_path, format=file_format, status="parsed"))
        dependencies += collector.dependencies
        issues += collector.issues
    return DependencyReport(sources=sources, dependencies=dependencies, issues=issues)
