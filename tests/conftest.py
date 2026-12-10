from collections.abc import Callable
from pathlib import Path

import pytest

from devops_mcp.services.context import ServiceContext
from support import GitRepo, build_context

ContextFactory = Callable[..., ServiceContext]


@pytest.fixture
def project_root(tmp_path: Path) -> Path:
    root = tmp_path / "project"
    root.mkdir()
    return root.resolve()


@pytest.fixture
def make_context(project_root: Path) -> ContextFactory:
    def factory(**overrides: object) -> ServiceContext:
        return build_context(project_root, **overrides)

    return factory


@pytest.fixture
def context(make_context: ContextFactory) -> ServiceContext:
    return make_context()


@pytest.fixture
def git_repo(project_root: Path) -> GitRepo:
    return GitRepo(project_root).init()


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"
