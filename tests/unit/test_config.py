import sys
from pathlib import Path

import pytest
from pydantic import ValidationError

from devops_mcp.config import DEFAULT_EXCLUDED_DIR_PATTERNS, ServerSettings, load_settings
from devops_mcp.errors import DevOpsMCPError, ErrorCode


@pytest.fixture
def project_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "project"
    directory.mkdir()
    return directory


def expect_configuration_error(
    project_root: str | Path | None, environ: dict[str, str]
) -> DevOpsMCPError:
    with pytest.raises(DevOpsMCPError) as captured:
        load_settings(project_root, environ=environ)
    assert captured.value.code is ErrorCode.INVALID_CONFIGURATION
    return captured.value


def test_root_with_dot_dot_segments_is_canonicalized(project_dir: Path) -> None:
    settings = load_settings(project_dir / ".." / "project", environ={})
    assert settings.project_root == project_dir.resolve()


def test_symlinked_root_resolves_to_its_real_target(tmp_path: Path, project_dir: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(project_dir, target_is_directory=True)
    assert load_settings(link, environ={}).project_root == project_dir.resolve()


def test_missing_root_is_rejected(tmp_path: Path) -> None:
    error = expect_configuration_error(tmp_path / "absent", {})
    assert "does not exist" in error.message


def test_file_as_root_is_rejected(tmp_path: Path) -> None:
    file_path = tmp_path / "file.txt"
    file_path.write_text("content")
    error = expect_configuration_error(file_path, {})
    assert "not a directory" in error.message


def test_filesystem_root_is_rejected() -> None:
    error = expect_configuration_error(Path("/"), {})
    assert "filesystem root" in error.message


def test_home_directory_is_rejected(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setenv("HOME", str(home))
    error = expect_configuration_error(home, {})
    assert "home directory" in error.message


def test_missing_root_configuration_explains_both_options() -> None:
    error = expect_configuration_error(None, {})
    assert "--project-root" in error.message
    assert "DEVOPS_MCP_PROJECT_ROOT" in error.message


def test_environment_root_is_used_without_explicit_root(project_dir: Path) -> None:
    settings = load_settings(environ={"DEVOPS_MCP_PROJECT_ROOT": str(project_dir)})
    assert settings.project_root == project_dir.resolve()


def test_explicit_root_takes_precedence_over_environment(tmp_path: Path, project_dir: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    settings = load_settings(project_dir, environ={"DEVOPS_MCP_PROJECT_ROOT": str(other)})
    assert settings.project_root == project_dir.resolve()


def test_numeric_limit_is_read_from_environment(project_dir: Path) -> None:
    settings = load_settings(project_dir, environ={"DEVOPS_MCP_MAX_FILE_BYTES": "2048"})
    assert settings.max_file_bytes == 2048


@pytest.mark.parametrize("raw_value", ["0", "-5", "abc", "999999999"])
def test_out_of_range_or_malformed_limit_is_rejected(project_dir: Path, raw_value: str) -> None:
    error = expect_configuration_error(project_dir, {"DEVOPS_MCP_MAX_FILE_BYTES": raw_value})
    assert "max_file_bytes" in error.message


def test_default_timeout_cannot_exceed_maximum_timeout(project_dir: Path) -> None:
    environ = {
        "DEVOPS_MCP_DEFAULT_TEST_TIMEOUT_SECONDS": "100",
        "DEVOPS_MCP_MAX_TEST_TIMEOUT_SECONDS": "50",
    }
    error = expect_configuration_error(project_dir, environ)
    assert "cannot exceed" in error.message


def test_extra_excluded_dirs_extend_rather_than_replace_defaults(project_dir: Path) -> None:
    environ = {"DEVOPS_MCP_EXTRA_EXCLUDED_DIRS": "generated, vendor ,"}
    settings = load_settings(project_dir, environ=environ)
    assert settings.excluded_dir_patterns == DEFAULT_EXCLUDED_DIR_PATTERNS | {"generated", "vendor"}


def test_excluded_pattern_containing_path_separator_is_rejected(project_dir: Path) -> None:
    error = expect_configuration_error(project_dir, {"DEVOPS_MCP_EXTRA_EXCLUDED_DIRS": "src/gen"})
    assert "invalid name pattern" in error.message


def test_missing_python_executable_is_rejected(tmp_path: Path, project_dir: Path) -> None:
    environ = {"DEVOPS_MCP_PYTHON_EXECUTABLE": str(tmp_path / "missing-python")}
    error = expect_configuration_error(project_dir, environ)
    assert "python_executable" in error.message


def test_non_executable_python_is_rejected(tmp_path: Path, project_dir: Path) -> None:
    fake_python = tmp_path / "python"
    fake_python.write_text("")
    fake_python.chmod(0o644)
    environ = {"DEVOPS_MCP_PYTHON_EXECUTABLE": str(fake_python)}
    error = expect_configuration_error(project_dir, environ)
    assert "not executable" in error.message


def test_default_python_is_the_running_interpreter_without_resolving_symlinks(
    project_dir: Path,
) -> None:
    settings = load_settings(project_dir, environ={})
    assert settings.python_executable == Path(sys.executable).absolute()


def test_settings_cannot_be_mutated_after_creation(project_dir: Path) -> None:
    settings = load_settings(project_dir, environ={})
    with pytest.raises(ValidationError):
        settings.__setattr__("max_file_bytes", 10**9)


def test_unknown_settings_are_rejected(project_dir: Path) -> None:
    with pytest.raises(ValidationError):
        ServerSettings.model_validate({"project_root": project_dir, "allow_shell": True})


def test_parent_of_home_directory_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    users_dir = tmp_path / "Users"
    home = users_dir / "someone"
    home.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    error = expect_configuration_error(users_dir, {})
    assert "home directory" in error.message


def test_project_inside_home_directory_is_allowed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    home = tmp_path / "home"
    project = home / "code" / "app"
    project.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(home))
    assert load_settings(project, environ={}).project_root == project.resolve()
