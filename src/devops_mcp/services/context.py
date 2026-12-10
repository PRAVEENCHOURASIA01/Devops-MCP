import threading
from dataclasses import dataclass, field

from devops_mcp.config import ServerSettings
from devops_mcp.services.paths import PathGuard
from devops_mcp.services.process import ProcessRunner


@dataclass(frozen=True)
class ServiceContext:
    """The shared dependencies every service receives."""

    settings: ServerSettings
    guard: PathGuard
    runner: ProcessRunner
    test_run_lock: threading.Lock = field(default_factory=threading.Lock)

    @classmethod
    def from_settings(cls, settings: ServerSettings) -> "ServiceContext":
        return cls(
            settings=settings,
            guard=PathGuard(settings),
            runner=ProcessRunner(settings.python_executable),
        )
