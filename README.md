# DevOps MCP

A local-first [Model Context Protocol](https://modelcontextprotocol.io) (MCP) server that gives an AI
assistant structured, policy-restricted access to **one** local software project: its files, Git
state, dependencies, quality signals, and pytest suite.

It is built with the official MCP Python SDK, Pydantic, and uv. It runs offline, needs no API keys,
and works with any MCP host. Nothing in it is specific to one AI vendor.

```text
AI host (Claude Desktop, VS Code, ...)  ──MCP over stdio──▶  devops-mcp  ──▶  one project directory
```

## Contents

- [Why this exists](#why-this-exists)
- [What it exposes](#what-it-exposes)
- [Quick start](#quick-start)
- [Connecting an MCP host](#connecting-an-mcp-host)
- [Configuration](#configuration)
- [Security model in one minute](#security-model-in-one-minute)
- [Project layout](#project-layout)
- [Development](#development)
- [What has and has not been verified](#what-has-and-has-not-been-verified)
- [Limitations](#limitations)
- [Documentation](#documentation)

## Why this exists

An assistant that can only see pasted snippets guesses about the rest of the project. An assistant
with an unrestricted shell can see everything, including `~/.ssh`, and can run anything. DevOps MCP
sits between those extremes:

- **Typed tools instead of a shell.** Each capability is a named tool with a JSON Schema for its
  input and output. The assistant cannot compose arbitrary commands.
- **One project, fixed at startup.** Every path is resolved and checked against the project root.
  Secrets such as `.env` and private keys are refused by name.
- **Read-only by default.** Only two tools execute code, and they are annotated as such so hosts can
  ask for confirmation. Only `git` and `python -m pytest` are ever started, never through a shell.
- **Facts separate from opinions.** The health report lists observed facts and heuristic
  recommendations in separate fields, so a model cannot pass off a guess as a measurement.

## What it exposes

### Tools (10)

| Tool | What it does | Executes project code? |
| --- | --- | --- |
| `inspect_project` | File tree, counts, and language breakdown | No |
| `read_project_file` | Read a text file or a line range | No |
| `search_codebase` | Literal text search with line numbers | No |
| `get_git_status` | Branch, upstream, staged/modified/untracked files | No |
| `get_recent_commits` | Recent commits (no author emails) | No |
| `inspect_git_diff` | Per-file stats and a size-limited unified diff | No |
| `run_project_tests` | Run `python -m pytest` with a timeout | **Yes** |
| `inspect_dependencies` | Parse `pyproject.toml` and `requirements*.txt` | No |
| `analyze_project_quality` | 10 heuristic checks with evidence | No |
| `generate_project_health_report` | Combined report; runs tests only if asked | Only with `include_tests=true` |

Full inputs, outputs, limits, and errors: [docs/TOOL_REFERENCE.md](docs/TOOL_REFERENCE.md).

### Resources (3)

| URI | Content |
| --- | --- |
| `project://overview` | Project summary: counts, languages, skipped directories |
| `project://health` | Health report without running tests |
| `project://config` | Active limits and policies (no absolute paths) |

### Prompts (2)

| Prompt | Purpose |
| --- | --- |
| `review_project` | Guided review using the tools, with an optional focus |
| `investigate_failing_tests` | Run tests, read failures and the diff, propose a cause |

Both prompts tell the model to treat file contents and tool output as untrusted data.

## Quick start

Requirements: [uv](https://docs.astral.sh/uv/) and `git`. uv installs a suitable Python (3.11+) if
you do not have one.

```bash
git clone <repository-url> devops-mcp
cd devops-mcp
uv sync
uv run devops-mcp demo
```

The demo copies a bundled sample project to a temporary directory, gives it a Git history, introduces
a bug, then starts the server **as a subprocess** and calls every capability over real MCP stdio. It
prints each result and checks it, and exits `0` when everything behaves as expected. Its full output
is in [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md).

To serve your own project over stdio:

```bash
uv run devops-mcp serve --project-root /path/to/your/project
```

The process then waits for an MCP client on stdin. Logs go to stderr, because stdout carries the
protocol.

## Connecting an MCP host

Generate a configuration entry that uses the absolute path of this environment's Python, so the host
does not need `uv` on its `PATH`:

```bash
uv run devops-mcp client-config --project-root /path/to/your/project
```

`--client` accepts `claude-desktop` (default), `vscode`, or `claude-code`. Host setup was **not**
verified end to end in a host application; see [docs/DEMO_GUIDE.md](docs/DEMO_GUIDE.md) for the steps
and status.

The server speaks MCP protocol version `2026-07-28` and also accepts the older `initialize`
handshake. Both were checked by sending raw JSON-RPC over stdio; see
[docs/MCP_PROTOCOL.md](docs/MCP_PROTOCOL.md).

### Streamable HTTP (optional)

```bash
uv run devops-mcp serve --project-root /path/to/project --transport streamable-http --port 8000
```

The endpoint is `http://127.0.0.1:8000/mcp`. The CLI refuses non-loopback hosts, and the SDK rejects
requests whose `Host` header is not a loopback name. There is **no authentication**: any local process
that can reach the port can call the tools. Prefer stdio.

## Configuration

Settings come from command-line flags and `DEVOPS_MCP_*` environment variables. Each field of
`ServerSettings` in [src/devops_mcp/config.py](src/devops_mcp/config.py) can be set with
`DEVOPS_MCP_<FIELD_NAME_IN_UPPERCASE>`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `DEVOPS_MCP_PROJECT_ROOT` | none | Project to expose, if `--project-root` is not given |
| `DEVOPS_MCP_PYTHON_EXECUTABLE` | the server's Python | Interpreter used for `python -m pytest` |
| `DEVOPS_MCP_MAX_FILE_BYTES` | 1,000,000 | Largest file `read_project_file` and search will read |
| `DEVOPS_MCP_MAX_SEARCH_RESULTS` | 200 | Matches per search |
| `DEVOPS_MCP_MAX_SEARCH_BYTES` | 50,000,000 | Total bytes one search may read |
| `DEVOPS_MCP_MAX_SCANNED_FILES` | 5,000 | Files visited per directory walk |
| `DEVOPS_MCP_MAX_DIFF_BYTES` | 200,000 | Diff text returned |
| `DEVOPS_MCP_MAX_PROCESS_OUTPUT_BYTES` | 100,000 | pytest stdout and stderr kept (the tail) |
| `DEVOPS_MCP_GIT_TIMEOUT_SECONDS` | 15 | Per Git command |
| `DEVOPS_MCP_DEFAULT_TEST_TIMEOUT_SECONDS` | 60 | pytest timeout when the caller gives none |
| `DEVOPS_MCP_MAX_TEST_TIMEOUT_SECONDS` | 300 | Upper bound on any requested timeout |
| `DEVOPS_MCP_EXTRA_EXCLUDED_DIRS` | none | Comma-separated directory names to skip, added to the defaults |

Numeric limits have upper bounds, and all values are validated at startup; an invalid value stops the server with
exit code 2 and a message on stderr. The blocked-secret patterns **cannot** be loosened through the
environment.

The project root must be an existing directory. The filesystem root, your home directory, and any
directory that contains your home directory are refused.

To run another project's tests with that project's dependencies, point
`DEVOPS_MCP_PYTHON_EXECUTABLE` at the project's own virtual environment, for example
`/path/to/project/.venv/bin/python`.

## Security model in one minute

| Threat | Control |
| --- | --- |
| Reading outside the project (`../`, absolute paths, symlinks) | Canonical resolution, then containment check; reads use `O_NOFOLLOW` |
| Reading secrets inside the project | Case-insensitive blocklist (`.env*`, keys, `.git`, `.netrc`, ...) |
| Command injection | No shell; fixed executables (`git`, `python`) with fixed arguments |
| Code execution through Git config in a cloned repo | fsmonitor, external diff, textconv, and filter drivers disabled per call |
| Resource exhaustion | Timeouts, process-group kill, bounded capture, size and count limits |
| Credential leakage via subprocesses | Minimal environment; no tokens passed to children |
| Prompt injection via file content | Output is data; prompts say so; no tool can write or send |

**`run_project_tests` runs the project's test code with your user's permissions.** The server limits
which program starts and for how long, but this is not an operating-system sandbox. Only use it on
code you trust, or run the whole server inside a container or VM.

Details, the audit findings, and the residual risks: [docs/SECURITY.md](docs/SECURITY.md).

## Project layout

```text
src/devops_mcp/
├── cli.py              Command line: serve, demo, client-config
├── server.py           Builds the MCPServer and registers capabilities
├── config.py           ServerSettings: validated limits and policies
├── errors.py           ErrorCode and DevOpsMCPError
├── models.py           Pydantic output models (become the tools' output schemas)
├── tools/              Thin MCP adapters: one module per capability area
├── resources/          project:// resources
├── prompts/            Prompt templates
├── services/           Business logic; no MCP imports
│   ├── paths.py        PathGuard: the only gate to the filesystem
│   ├── process.py      ProcessRunner: the only place subprocess is used
│   ├── filesystem.py   Walk, read, search
│   ├── git_service.py  Hardened Git invocations and parsers
│   ├── test_runner.py  pytest execution
│   ├── dependency_service.py, quality_analyzer.py, health.py
├── demo.py             Scripted stdio demo
└── client_config.py    Host configuration snippets
examples/sample_project/  Demo target
scripts/check_no_comments.py  Enforces the no-comments rule
tests/unit, tests/integration
```

Architecture and request flow: [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Development

```bash
uv sync
uv run pytest
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run python scripts/check_no_comments.py
```

CI ([.github/workflows/ci.yml](.github/workflows/ci.yml)) runs the same checks, and the tests on
Ubuntu and macOS with Python 3.11 and 3.13. See [CONTRIBUTING.md](CONTRIBUTING.md).

## What has and has not been verified

| Claim | Status |
| --- | --- |
| Test suite passes on Python 3.11, 3.12, 3.13 | Verified locally on macOS (Apple Silicon) |
| Linux | Configured in CI; depends on the first CI run |
| Windows | **Not supported or tested**. Process-group handling and `O_NOFOLLOW` are POSIX features |
| End-to-end demo over stdio | Verified, including from a fresh copy with an empty uv cache |
| Protocol `2026-07-28` and the legacy `initialize` handshake | Verified with raw JSON-RPC over stdio |
| HTTP DNS-rebinding protection | Verified manually (forged `Host` header returns 421) |
| Claude Desktop, VS Code, Claude Code, MCP Inspector | **Not verified** in the host applications |

## Limitations

- Python projects only for tests and dependencies (pytest; `pyproject.toml` and `requirements*.txt`).
- Search is literal text, not regex or semantic search.
- One project per server process. Run several servers for several projects.
- Quality checks are presence heuristics, not a code review or a security audit.
- Hardlinks inside the project that point to outside files are not detected.
- Git LFS and other filter drivers are disabled for the Git commands the server runs, so diffs show
  pointer files rather than smudged content.

## Documentation

| Document | Contents |
| --- | --- |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | Layers, request flow, module responsibilities |
| [MCP_PROTOCOL.md](docs/MCP_PROTOCOL.md) | MCP concepts with captured wire messages from this server |
| [TOOL_REFERENCE.md](docs/TOOL_REFERENCE.md) | Every tool, resource, and prompt in detail |
| [SECURITY.md](docs/SECURITY.md) | Threat model, controls, audit findings, residual risk |
| [DEMO_GUIDE.md](docs/DEMO_GUIDE.md) | Demo walkthrough and host setup |
| [TROUBLESHOOTING.md](docs/TROUBLESHOOTING.md) | Symptoms, causes, and fixes |
| [DESIGN_DECISIONS.md](docs/DESIGN_DECISIONS.md) | Choices made and alternatives rejected |
| [CONTRIBUTING.md](CONTRIBUTING.md) | Development workflow and rules |

## License

[MIT](LICENSE)
