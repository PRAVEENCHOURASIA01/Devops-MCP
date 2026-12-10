from pathlib import Path

import pytest

from devops_mcp.errors import DevOpsMCPError, ErrorCode
from devops_mcp.services.context import ServiceContext
from devops_mcp.services.paths import read_regular_file_bytes
from support import write_files


def resolve_error(context: ServiceContext, raw_path: str) -> DevOpsMCPError:
    with pytest.raises(DevOpsMCPError) as captured:
        context.guard.resolve(raw_path)
    return captured.value


@pytest.fixture
def outside_dir(tmp_path: Path) -> Path:
    directory = tmp_path / "outside"
    directory.mkdir()
    (directory / "secret.txt").write_text("outside secret")
    return directory


def test_relative_path_inside_root_resolves(context: ServiceContext, project_root: Path) -> None:
    write_files(project_root, {"src/app.py": "print('hi')"})
    assert context.guard.resolve("src/app.py") == project_root / "src" / "app.py"
    assert context.guard.resolve("src/../src/app.py") == project_root / "src" / "app.py"


@pytest.mark.parametrize(
    "raw_path", ["../outside/secret.txt", "src/../../outside/secret.txt", "../../../../etc/passwd"]
)
def test_parent_traversal_is_rejected(
    context: ServiceContext, project_root: Path, outside_dir: Path, raw_path: str
) -> None:
    (project_root / "src").mkdir()
    assert resolve_error(context, raw_path).code is ErrorCode.PATH_OUTSIDE_ROOT


@pytest.mark.parametrize("raw_path", ["/etc/passwd", "~/.ssh/id_rsa"])
def test_absolute_and_home_paths_are_rejected(context: ServiceContext, raw_path: str) -> None:
    assert resolve_error(context, raw_path).code is ErrorCode.PATH_OUTSIDE_ROOT


def test_escape_check_does_not_reveal_whether_outside_files_exist(
    context: ServiceContext, outside_dir: Path
) -> None:
    existing = resolve_error(context, "../outside/secret.txt")
    missing = resolve_error(context, "../outside/missing.txt")
    assert existing.code is missing.code is ErrorCode.PATH_OUTSIDE_ROOT


def test_symlinked_file_pointing_outside_is_rejected(
    context: ServiceContext, project_root: Path, outside_dir: Path
) -> None:
    (project_root / "innocent.txt").symlink_to(outside_dir / "secret.txt")
    assert resolve_error(context, "innocent.txt").code is ErrorCode.PATH_OUTSIDE_ROOT


def test_file_inside_symlinked_directory_pointing_outside_is_rejected(
    context: ServiceContext, project_root: Path, outside_dir: Path
) -> None:
    (project_root / "linked").symlink_to(outside_dir, target_is_directory=True)
    assert resolve_error(context, "linked/secret.txt").code is ErrorCode.PATH_OUTSIDE_ROOT


def test_symlink_to_file_inside_root_is_allowed(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, {"docs/real.md": "# doc"})
    (project_root / "alias.md").symlink_to(project_root / "docs" / "real.md")
    assert context.guard.resolve("alias.md") == project_root / "docs" / "real.md"


def test_symlink_loop_fails_cleanly_without_escaping(
    context: ServiceContext, project_root: Path
) -> None:
    (project_root / "loop_a").symlink_to(project_root / "loop_b")
    (project_root / "loop_b").symlink_to(project_root / "loop_a")
    error = resolve_error(context, "loop_a")
    assert error.code in {ErrorCode.INVALID_ARGUMENT, ErrorCode.PATH_NOT_FOUND}


@pytest.mark.parametrize(
    "raw_path", [".env", "config/.env.production", ".git/config", "keys/id_rsa", "certs/server.pem"]
)
def test_secret_and_vcs_paths_are_blocked(
    context: ServiceContext, project_root: Path, raw_path: str
) -> None:
    write_files(project_root, {raw_path: "TOKEN=abc"})
    assert resolve_error(context, raw_path).code is ErrorCode.PATH_BLOCKED


def test_innocently_named_symlink_to_blocked_file_is_blocked(
    context: ServiceContext, project_root: Path
) -> None:
    write_files(project_root, {".env": "TOKEN=abc"})
    (project_root / "settings.txt").symlink_to(project_root / ".env")
    assert resolve_error(context, "settings.txt").code is ErrorCode.PATH_BLOCKED


def test_missing_path_inside_root_is_not_found(context: ServiceContext) -> None:
    assert resolve_error(context, "nope.txt").code is ErrorCode.PATH_NOT_FOUND


@pytest.mark.parametrize("raw_path", ["", "a\x00b", "x" * 2000])
def test_malformed_path_arguments_are_invalid(context: ServiceContext, raw_path: str) -> None:
    assert resolve_error(context, raw_path).code is ErrorCode.INVALID_ARGUMENT


def test_error_messages_never_contain_the_absolute_root(
    context: ServiceContext, project_root: Path, outside_dir: Path
) -> None:
    for raw_path in ["../outside/secret.txt", "missing.txt", "/etc/passwd"]:
        assert str(project_root) not in str(resolve_error(context, raw_path))


def test_relative_display_of_root_is_dot(context: ServiceContext, project_root: Path) -> None:
    assert context.guard.relative(project_root) == "."


def test_reader_refuses_symlink_in_final_component(project_root: Path, tmp_path: Path) -> None:
    target = tmp_path / "target.txt"
    target.write_text("data")
    link = project_root / "link.txt"
    link.symlink_to(target)
    with pytest.raises(OSError, match=r"symbolic links|Too many levels"):
        read_regular_file_bytes(link, 100)


def test_reader_returns_one_byte_beyond_limit_to_detect_oversize(project_root: Path) -> None:
    path = project_root / "big.txt"
    path.write_text("x" * 50)
    assert len(read_regular_file_bytes(path, 10)) == 11


@pytest.mark.parametrize("variant", [".ENV", ".Env", ".GIT/config", "Keys/ID_RSA", "cert.PEM"])
def test_blocklist_is_case_insensitive(
    context: ServiceContext, project_root: Path, variant: str
) -> None:
    write_files(project_root, {".env": "TOKEN=abc", ".git/config": "[core]", "keys/id_rsa": "k"})
    write_files(project_root, {"cert.pem": "c"})
    assert resolve_error(context, variant).code is ErrorCode.PATH_BLOCKED
