# DevOps MCP

A local-first Model Context Protocol server that exposes developer-environment capabilities
(project exploration, Git inspection, controlled test execution, dependency and quality analysis)
to AI assistants through validated, policy-restricted MCP tools.

> Status: under active development. The full README, demo guide, and documentation are written in a
> later phase. Nothing described here should be considered complete until that phase lands.

## Development setup

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync
uv run pytest
```
