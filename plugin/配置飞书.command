#!/bin/zsh
set -eu
cd "${0:A:h}"
export PATH="/opt/homebrew/bin:/usr/local/bin:$HOME/.local/bin:$HOME/.npm-global/bin:$PATH"
if ! command -v python3.14 >/dev/null; then
  echo "请先安装 Python 3.14（brew install python@3.14），再重新运行。"
  exit 1
fi
if ! python3.14 -B -c 'from setup_feishu import cli; cli()' 2>/dev/null; then
  npm install --prefix .tools @larksuite/cli@1.0.101
fi
exec python3.14 -B mentor.py setup "$@"
