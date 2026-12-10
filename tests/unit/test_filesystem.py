import os
from pathlib import Path

import pytest

from conftest import ContextFactory
from devops_mcp.errors import DevOpsMCPError, ErrorCode
from devops_mcp.services.context import ServiceContext
from devops_mcp.services.filesystem import inspect_project, read_project_file, search_codebase
from support import write_files

SAMPLE_FILES: dict[str, str | bytes] = {
    "README.md": "# Sample\n",
    "src/app/__init__.py": "",
    "src/app/core.py": "def add(a, b):\n    return a + b\n\nTODO_MARKER = 'Find Me'\n",
    "src/app/web.js": "const findMe = 'find me';\n",
    "tests/test_core.py": (
        "from app.core import add\n\ndef test_add():\n    assert add(1, 2) == 3\n"
    ),
    ".venv/lib/site.py": "find me in venv\n",
    "node_modules/pkg/index.js": "find me in node_modules\n",
    "src/app/__pycache__/core.cpython-312.pyc": b"\x00\x01find me",
    "assets/logo.png": b"\x89PNG\x00\x00find me",
    ".env": "SECRET=find me\n",
}


@pytest.fixture
def sample(project_root: Path) -> Path:
    write_files(project_root, SAMPLE_FILES)
    return project_root


def expect_error(code: ErrorCode, function: object, *args: object, **kwargs: object) -> None:
    assert callable(function)
    with pytest.raises(DevOpsMCPError) as captured:
        function(*args, **kwargs)
    assert captured.value.code is code


def test_inspect_counts_files_languages_and_skips_excluded_dirs(
    context: ServiceContext, sample: Path
) -> None:
    overview = inspect_project(context)
    paths = {entry.path for entry in overview.entries}
    assert "src/app/core.py" in paths
    assert not any(p.startswith((".venv", "node_modules")) or "__pycache__" in p for p in paths)
    assert overview.file_count == 7
    assert {".venv", "node_modules", "__pycache__"} <= set(overview.skipped_excluded_dirs)
    languages = {stat.language: stat.file_count for stat in overview.languages}
    assert languages["Python"] == 3
    assert languages["JavaScript"] == 1
    assert overview.extension_counts[".py"] == 3
    assert overview.scan_truncated is False
    assert overview.entries_truncated is False


def test_inspect_lists_but_never_follows_symlinked_directories(
    context: ServiceContext, project_root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    write_files(outside, {"a.py": "", "b.py": ""})
    (project_root / "external").symlink_to(outside, target_is_directory=True)
    overview = inspect_project(context)
    assert overview.file_count == 0
    assert overview.skipped_symlinks == 1
    assert [(e.path, e.kind) for e in overview.entries] == [("external", "symlink")]


def test_max_depth_limits_how_deep_entries_are_listed(
    context: ServiceContext, sample: Path
) -> None:
    overview = inspect_project(context, max_depth=1)
    assert all("/" not in entry.path for entry in overview.entries)
    assert overview.max_depth == 1


def test_requested_depth_is_capped_by_configuration(
    make_context: ContextFactory, sample: Path
) -> None:
    overview = inspect_project(make_context(max_tree_depth=2), max_depth=30)
    assert overview.max_depth == 2


def test_entry_limit_truncates_listing_but_keeps_counting(
    make_context: ContextFactory, sample: Path
) -> None:
    overview = inspect_project(make_context(max_tree_entries=2))
    assert len(overview.entries) == 2
    assert overview.entries_truncated is True
    assert overview.file_count == 7


def test_scan_limit_stops_traversal_and_reports_it(
    make_context: ContextFactory, sample: Path
) -> None:
    overview = inspect_project(make_context(max_scanned_files=3))
    assert overview.scan_truncated is True
    assert overview.file_count + overview.directory_count == 3


def test_inspect_subdirectory_and_reject_files_or_escapes(
    context: ServiceContext, sample: Path
) -> None:
    assert inspect_project(context, subpath="src").subpath == "src"
    expect_error(ErrorCode.NOT_A_DIRECTORY, inspect_project, context, subpath="README.md")
    expect_error(ErrorCode.PATH_OUTSIDE_ROOT, inspect_project, context, subpath="..")
    expect_error(ErrorCode.INVALID_ARGUMENT, inspect_project, context, max_depth=0)


def test_read_returns_requested_line_range(context: ServiceContext, sample: Path) -> None:
    content = read_project_file(context, "src/app/core.py", start_line=1, end_line=2)
    assert content.content == "def add(a, b):\n    return a + b\n"
    assert (content.total_lines, content.start_line, content.end_line) == (4, 1, 2)


def test_read_clamps_end_line_and_strips_utf8_bom(
    context: ServiceContext, project_root: Path
) -> None:
    (project_root / "bom.txt").write_bytes(b"\xef\xbb\xbfhello\nworld\n")
    content = read_project_file(context, "bom.txt", end_line=99)
    assert content.content == "hello\nworld\n"
    assert content.end_line == 2


@pytest.mark.parametrize(("start", "end"), [(0, None), (3, 2), (50, None)])
def test_read_rejects_invalid_line_ranges(
    context: ServiceContext, sample: Path, start: int, end: int | None
) -> None:
    expect_error(
        ErrorCode.INVALID_ARGUMENT,
        read_project_file,
        context,
        "src/app/core.py",
        start_line=start,
        end_line=end,
    )


def test_read_enforces_size_limit(make_context: ContextFactory, sample: Path) -> None:
    expect_error(
        ErrorCode.FILE_TOO_LARGE,
        read_project_file,
        make_context(max_file_bytes=10),
        "src/app/core.py",
    )


def test_read_rejects_binary_non_utf8_and_directories(
    context: ServiceContext, sample: Path, project_root: Path
) -> None:
    (project_root / "latin1.txt").write_bytes("café".encode("latin-1"))
    expect_error(ErrorCode.UNSUPPORTED_FILE_TYPE, read_project_file, context, "assets/logo.png")
    expect_error(ErrorCode.UNSUPPORTED_FILE_TYPE, read_project_file, context, "latin1.txt")
    expect_error(ErrorCode.NOT_A_FILE, read_project_file, context, "src")


def test_read_refuses_secrets_and_escapes(context: ServiceContext, sample: Path) -> None:
    expect_error(ErrorCode.PATH_BLOCKED, read_project_file, context, ".env")
    expect_error(ErrorCode.PATH_OUTSIDE_ROOT, read_project_file, context, "../../etc/hosts")


def test_search_is_case_insensitive_by_default_and_skips_ignored_content(
    context: ServiceContext, sample: Path
) -> None:
    result = search_codebase(context, "find me")
    found = {(match.path, match.line_number) for match in result.matches}
    assert found == {("src/app/core.py", 4), ("src/app/web.js", 1)}
    assert result.files_skipped_unreadable == 1
    assert result.truncated is False


def test_search_case_sensitive_mode(context: ServiceContext, sample: Path) -> None:
    result = search_codebase(context, "Find Me", case_sensitive=True)
    assert [match.path for match in result.matches] == ["src/app/core.py"]


@pytest.mark.parametrize("extension", ["py", ".py", ".PY"])
def test_search_extension_filter_is_normalized(
    context: ServiceContext, sample: Path, extension: str
) -> None:
    result = search_codebase(context, "find me", extensions=[extension])
    assert result.extensions == [".py"]
    assert {match.path for match in result.matches} == {"src/app/core.py"}


def test_search_result_limit_sets_truncated_only_when_more_exist(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, {"many.txt": "needle\n" * 5})
    assert search_codebase(context, "needle", max_results=5).truncated is False
    limited = search_codebase(context, "needle", max_results=3)
    assert len(limited.matches) == 3
    assert limited.truncated is True


def test_search_truncates_very_long_lines(make_context: ContextFactory, project_root: Path) -> None:
    write_files(project_root, {"long.txt": "needle" + "x" * 1000 + "\n"})
    match = search_codebase(make_context(max_line_chars=20), "needle").matches[0]
    assert len(match.line) == 20
    assert match.line_truncated is True


@pytest.mark.parametrize(
    ("query", "extensions"), [("", None), ("a\nb", None), ("x" * 201, None), ("ok", ["../py"])]
)
def test_search_rejects_invalid_arguments(
    context: ServiceContext, query: str, extensions: list[str] | None
) -> None:
    expect_error(ErrorCode.INVALID_ARGUMENT, search_codebase, context, query, extensions=extensions)


def test_search_stops_at_total_byte_budget(
    make_context: ContextFactory, project_root: Path
) -> None:
    write_files(project_root, {f"file{i}.txt": "needle " + "x" * 100 for i in range(10)})
    result = search_codebase(make_context(max_search_bytes=350), "needle")
    assert result.truncated is True
    assert result.files_scanned == 3


def test_file_vanishing_during_scan_does_not_crash(
    context: ServiceContext, project_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    write_files(project_root, {"stable.py": "x", "vanishing.py": "y"})
    original_stat = os.DirEntry.stat

    def flaky_stat(entry: os.DirEntry[str], *, follow_symlinks: bool = True) -> os.stat_result:
        if entry.name == "vanishing.py":
            raise FileNotFoundError(entry.path)
        return original_stat(entry, follow_symlinks=follow_symlinks)

    monkeypatch.setattr(os.DirEntry, "stat", flaky_stat)
    overview = inspect_project(context)
    assert [entry.path for entry in overview.entries] == ["stable.py"]
