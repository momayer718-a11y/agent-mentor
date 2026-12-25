#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.npm-global/bin:$PATH"
if ! command -v codex >/dev/null; then
  export PATH="/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin:$PATH"
fi
codex plugin marketplace add "$PWD"
codex plugin add agent-mentor@mentor-local
exec ./plugin/配置飞书.command "$@"
