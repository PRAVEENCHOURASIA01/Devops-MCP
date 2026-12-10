from pathlib import Path

from conftest import ContextFactory
from devops_mcp.services.context import ServiceContext
from devops_mcp.services.dependency_service import inspect_dependencies
from support import write_files

PYPROJECT = """
[project]
name = "demo"
dependencies = ["Requests[socks]>=2.31", "pydantic_core==2.*; python_version >= '3.11'"]

[project.optional-dependencies]
docs = ["mkdocs>=1.5"]

[dependency-groups]
dev = ["pytest>=8", {include-group = "lint"}]
lint = ["ruff"]
"""

REQUIREMENTS = """# pinned runtime deps
flask==3.0.0  # web framework
-r base.txt
numpy>=1.26 \\
    ; python_version < "3.13"
torch==2.4.0 --hash=sha256:abc123
not a valid requirement!!

"""


def test_pyproject_dependencies_groups_extras_and_markers(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, {"pyproject.toml": PYPROJECT})
    report = inspect_dependencies(context)
    by_name = {dependency.normalized_name: dependency for dependency in report.dependencies}
    assert set(by_name) == {"requests", "pydantic-core", "mkdocs", "pytest", "ruff"}
    requests = by_name["requests"]
    assert (requests.name, requests.specifier, requests.extras) == ("Requests", ">=2.31", ["socks"])
    assert by_name["pydantic-core"].marker == 'python_version >= "3.11"'
    assert by_name["mkdocs"].group == "optional:docs"
    assert by_name["pytest"].group == "group:dev"
    assert report.issues == []
    assert [(s.path, s.status) for s in report.sources] == [("pyproject.toml", "parsed")]


def test_requirements_comments_options_continuations_and_invalid_lines(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, {"requirements.txt": REQUIREMENTS})
    report = inspect_dependencies(context)
    specs = {d.name: (d.specifier, d.marker, d.group) for d in report.dependencies}
    assert specs == {
        "flask": ("==3.0.0", None, "main"),
        "numpy": (">=1.26", 'python_version < "3.13"', "main"),
        "torch": ("==2.4.0", None, "main"),
    }
    problems = {issue.location: issue.problem for issue in report.issues}
    assert "not followed" in problems["line 3"]
    assert "invalid requirement" in problems["line 7"]


def test_requirements_group_is_derived_from_file_name(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, {"requirements-dev.txt": "pytest\n", "requirements/ci.txt": "tox\n"})
    groups = {d.name: (d.group, d.source) for d in inspect_dependencies(context).dependencies}
    assert groups == {
        "pytest": ("dev", "requirements-dev.txt"),
        "tox": ("ci", "requirements/ci.txt"),
    }


def test_malformed_toml_is_reported_while_other_files_still_parse(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(
        project_root, {"pyproject.toml": "[project\nname = ", "requirements.txt": "flask\n"}
    )
    report = inspect_dependencies(context)
    statuses = {source.path: source for source in report.sources}
    assert statuses["pyproject.toml"].status == "malformed"
    assert statuses["pyproject.toml"].error is not None
    assert "Invalid TOML" in statuses["pyproject.toml"].error
    assert [d.name for d in report.dependencies] == ["flask"]


def test_wrongly_typed_pyproject_fields_become_issues(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(
        project_root,
        {
            "pyproject.toml": (
                '[project]\ndependencies = "requests"\n[dependency-groups]\ndev = [1]\n'
            )
        },
    )
    problems = {i.location: i.problem for i in inspect_dependencies(context).issues}
    assert problems["project.dependencies"] == "expected a list of requirement strings"
    assert problems["dependency-groups.dev[0]"] == "expected a requirement string"


def test_project_without_dependency_files_reports_nothing(context: ServiceContext) -> None:
    report = inspect_dependencies(context)
    assert (report.sources, report.dependencies, report.issues) == ([], [], [])


def test_symlinked_requirements_outside_root_are_not_read(
    context: ServiceContext, project_root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "secret-requirements.txt"
    outside.write_text("private-package==1.0\n")
    (project_root / "requirements.txt").symlink_to(outside)
    report = inspect_dependencies(context)
    assert report.dependencies == []
    assert report.sources[0].status == "unreadable"
    assert report.sources[0].error is not None
    assert report.sources[0].error.startswith("PATH_OUTSIDE_ROOT")


def test_oversized_dependency_file_is_unreadable(
    make_context: ContextFactory, project_root: Path
) -> None:
    write_files(project_root, {"requirements.txt": "flask\n" * 100})
    source = inspect_dependencies(make_context(max_file_bytes=50)).sources[0]
    assert source.status == "unreadable"
    assert source.error is not None
    assert source.error.startswith("FILE_TOO_LARGE")


def test_symlinked_requirements_directory_outside_root_is_ignored(
    context: ServiceContext, project_root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside-reqs"
    write_files(outside, {"private.txt": "secret-package\n"})
    (project_root / "requirements").symlink_to(outside, target_is_directory=True)
    assert inspect_dependencies(context).sources == []
