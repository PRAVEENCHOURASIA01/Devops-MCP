#!/usr/bin/env bash
cd "$(dirname "$0")" || exit 1
export PATH="$HOME/.local/bin:$HOME/.cargo/bin:/opt/homebrew/bin:/usr/local/bin:$PATH"

pause_before_exit() {
  if [ -t 0 ]; then
    read -r -p "Press Enter to close this window."
  fi
}

if ! command -v uv >/dev/null 2>&1; then
  echo "DevOps MCP needs uv, and it is not installed on this computer."
  echo "Install it once from https://docs.astral.sh/uv/getting-started/installation/"
  echo "then open this launcher again."
  pause_before_exit
  exit 1
fi

if ! command -v git >/dev/null 2>&1; then
  echo "Git is not installed. The dashboard needs it for the Git tools and the sample project."
  pause_before_exit
  exit 1
fi

echo "Starting the DevOps MCP dashboard."
echo "The first start downloads Python packages, so it needs internet access and can take a minute."
uv run --frozen devops-mcp ui "$@"
status=$?
if [ "$status" -ne 0 ]; then
  echo "The dashboard stopped with exit code $status."
  pause_before_exit
fi
exit "$status"
