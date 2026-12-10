import os
import subprocess
from pathlib import Path

from devops_mcp.config import ServerSettings
from devops_mcp.services.context import ServiceContext

GIT_IDENTITY_ARGUMENTS = (
    "-c",
    "user.name=Test Author",
    "-c",
    "user.email=author@example.test",
    "-c",
    "commit.gpgsign=false",
    "-c",
    "init.defaultBranch=main",
)


def build_context(project_root: Path, **overrides: object) -> ServiceContext:
    settings = ServerSettings.model_validate({"project_root": project_root, **overrides})
    return ServiceContext.from_settings(settings)


def write_files(root: Path, files: dict[str, str | bytes]) -> None:
    for relative_path, content in files.items():
        target = root / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content)


class GitRepo:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.commit_count = 0

    def run(self, *arguments: str) -> str:
        completed = subprocess.run(
            ["git", *GIT_IDENTITY_ARGUMENTS, *arguments],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=True,
        )
        return completed.stdout

    def init(self) -> "GitRepo":
        self.run("init", "-q", "-b", "main")
        return self

    def commit(self, message: str, files: dict[str, str | bytes] | None = None) -> str:
        write_files(self.root, files or {})
        self.run("add", "-A")
        self.commit_count += 1
        timestamp = f"2026-01-{self.commit_count:02d}T10:00:00+00:00"
        subprocess.run(
            ["git", *GIT_IDENTITY_ARGUMENTS, "commit", "-q", "--allow-empty", "-m", message],
            cwd=self.root,
            check=True,
            env={
                **os.environ,
                "GIT_AUTHOR_DATE": timestamp,
                "GIT_COMMITTER_DATE": timestamp,
            },
        )
        return self.run("rev-parse", "HEAD").strip()
