import logging
import shutil
import sys
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

import anyio
from anyio.abc import TaskGroup, TaskStatus
from mcp import Client, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.shared.exceptions import MCPError
from mcp.types import Implementation
from pydantic import BaseModel

from devops_mcp import __version__
from devops_mcp.config import load_settings
from devops_mcp.demo import prepare_workspace
from devops_mcp.errors import DevOpsMCPError, ErrorCode
from devops_mcp.ui.wire import RecordingTransport, WireLog

CallKind = Literal["tool", "resource", "prompt"]
CLIENT_INFO = Implementation(name="devops-mcp-dashboard", version=__version__)
logger = logging.getLogger("devops_mcp.ui")


@dataclass(frozen=True)
class OpenProject:
    root: Path
    is_sample: bool


def dump(model: BaseModel) -> Any:
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


class DashboardSession:
    """Owns one live MCP client connected over stdio to a `devops-mcp serve` subprocess."""

    def __init__(self, task_group: TaskGroup, python_executable: Path | None = None) -> None:
        self.wire = WireLog()
        self.project: OpenProject | None = None
        self.connection_error: str | None = None
        self._task_group = task_group
        self._python = python_executable or Path(sys.executable)
        self._lock = anyio.Lock()
        self._client: Client | None = None
        self._stop: anyio.Event | None = None
        self._done: anyio.Event | None = None
        self._sample_workspaces: list[Path] = []

    async def open_project(self, path: str) -> None:
        settings = load_settings(path)
        await self._connect(OpenProject(settings.project_root, is_sample=False))

    async def open_sample(self) -> None:
        workspace = Path(tempfile.mkdtemp(prefix="devops-mcp-dashboard-"))
        self._sample_workspaces.append(workspace)
        try:
            project = await anyio.to_thread.run_sync(prepare_workspace, workspace)
        except BaseException:
            self._remove_sample_workspaces(keep=None)
            raise
        await self._connect(OpenProject(project, is_sample=True))

    async def close(self) -> None:
        async with self._lock:
            await self._disconnect()
        self._remove_sample_workspaces(keep=None)

    def _remove_sample_workspaces(self, keep: Path | None) -> None:
        remaining = []
        for workspace in self._sample_workspaces:
            if keep is not None and keep.is_relative_to(workspace):
                remaining.append(workspace)
                continue
            try:
                shutil.rmtree(workspace)
            except FileNotFoundError:
                continue
            except OSError as error:
                logger.warning("Could not delete sample workspace %s: %s", workspace, error)
                remaining.append(workspace)
        self._sample_workspaces = remaining

    def require_client(self) -> Client:
        if self._client is None:
            raise DevOpsMCPError(
                ErrorCode.INVALID_CONFIGURATION,
                self.connection_error or "No project is open. Choose a project first.",
            )
        return self._client

    async def describe(self) -> dict[str, Any]:
        if self._client is None or self.project is None:
            return {"connected": False, "error": self.connection_error, "project": None}
        client = self._client
        info = client.server_info
        return {
            "connected": True,
            "error": None,
            "project": {
                "root": str(self.project.root),
                "name": self.project.root.name,
                "is_sample": self.project.is_sample,
            },
            "server": {
                "info": dump(info) if info else None,
                "protocol_version": client.protocol_version,
                "instructions": client.instructions,
                "transport": "stdio",
                "command": self._server_command(self.project.root),
            },
            "tools": [dump(tool) for tool in (await client.list_tools()).tools],
            "resources": [dump(item) for item in (await client.list_resources()).resources],
            "prompts": [dump(prompt) for prompt in (await client.list_prompts()).prompts],
        }

    async def call(self, kind: CallKind, target: str, arguments: dict[str, Any]) -> dict[str, Any]:
        client = self.require_client()
        first_sequence = self.wire.latest_sequence()
        started = time.perf_counter()
        try:
            result = await self._dispatch(client, kind, target, arguments)
        except MCPError as error:
            return self._outcome(first_sequence, started, error=str(error))
        return self._outcome(first_sequence, started, result=dump(result))

    async def _dispatch(
        self, client: Client, kind: CallKind, target: str, arguments: dict[str, Any]
    ) -> BaseModel:
        if kind == "tool":
            return await client.call_tool(target, arguments)
        if kind == "resource":
            return await client.read_resource(target)
        string_arguments = {key: str(value) for key, value in arguments.items()}
        return await client.get_prompt(target, string_arguments)

    def _outcome(
        self,
        first_sequence: int,
        started: float,
        result: Any = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        return {
            "duration_ms": round((time.perf_counter() - started) * 1000, 1),
            "result": result,
            "error": error,
            "wire_after": first_sequence,
        }

    def _server_command(self, root: Path) -> list[str]:
        return [str(self._python), "-m", "devops_mcp", "serve", "--project-root", str(root)]

    async def _connect(self, project: OpenProject) -> None:
        async with self._lock:
            await self._disconnect()
            self.wire.clear()
            self.connection_error = None
            stop, done = anyio.Event(), anyio.Event()
            await self._task_group.start(self._run, project, stop, done)
            self._stop, self._done = stop, done
            self._remove_sample_workspaces(keep=project.root)

    async def _disconnect(self) -> None:
        if self._stop is None or self._done is None:
            return
        self._stop.set()
        await self._done.wait()
        self._stop = self._done = None

    async def _run(
        self,
        project: OpenProject,
        stop: anyio.Event,
        done: anyio.Event,
        *,
        task_status: TaskStatus[None],
    ) -> None:
        command = self._server_command(project.root)
        parameters = StdioServerParameters(
            command=command[0], args=[*command[1:], "--log-level", "ERROR"]
        )
        transport = RecordingTransport(stdio_client(parameters), self.wire)
        connected = False
        try:
            async with Client(transport, client_info=CLIENT_INFO) as client:
                self._client, self.project = client, project
                connected = True
                task_status.started()
                await stop.wait()
        except Exception as error:
            if not connected:
                raise
            self.connection_error = "The MCP server stopped unexpectedly. Reopen the project."
            logger.warning("MCP server connection ended: %s", error)
        finally:
            self._client = None
            if connected and self.connection_error is None and not stop.is_set():
                self.connection_error = "The MCP server stopped unexpectedly. Reopen the project."
            done.set()
