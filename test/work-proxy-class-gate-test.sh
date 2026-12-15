#!/usr/bin/env bash
# Non-work machines must never reach the internal AI proxy, even when an
# endpoint and credential helper are provisioned. No network, no installed CLIs.
set -euo pipefail

repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
export HOME="$tmp/home"
mkdir -p "$HOME/.pi/agent/bin" "$HOME/.local/bin" "$HOME/.config/dots"

printf '#!/bin/sh\nprintf "direct:%%s\\n" "$*"\n' > "$HOME/.pi/agent/bin/pi"
printf '#!/bin/sh\ntouch "$HOME/minted"\n' > "$HOME/.local/bin/internal-ai-proxy-api-key-helper"
for tool in claude codex; do
  printf '#!/bin/sh\ntouch "$HOME/launched"\n' > "$HOME/.local/bin/$tool"
done
chmod +x "$HOME"/.pi/agent/bin/pi "$HOME"/.local/bin/*
printf 'http://127.0.0.1:1\n' > "$HOME/.config/dots/pi-work-proxy-url"
ln -s "$HOME/.pi/agent/bin/pi" "$HOME/.local/bin/pi"
export PATH="$HOME/.local/bin:$PATH" INTERNAL_AI_PROXY_URL=http://127.0.0.1:1

check_class() {
  local out tool
  out=$(env "$@" "$repo_root/bin/pi-work-proxy" prompt)
  [[ "$out" == "direct:prompt" ]] || assertion_failed 'non-work Pi did not launch directly'
  if env "$@" "$repo_root/bin/pi-work-proxy-link" on 2>/dev/null; then
    echo "pi-work-proxy-link enabled on a non-work machine" >&2
    return 1
  fi
  [[ $(readlink "$HOME/.local/bin/pi") == "$HOME/.pi/agent/bin/pi" ]] ||
    assertion_failed 'non-work proxy setup replaced the Pi symlink'
  for tool in claude codex; do
    if env "$@" "$repo_root/bin/ai-proxy" "$tool" 2>/dev/null; then
      echo "ai-proxy launched $tool on a non-work machine" >&2
      return 1
    fi
  done
}

check_class MACHINE_CLASS=personal
check_class MACHINE_CLASS=
check_class -u MACHINE_CLASS
[[ ! -e "$HOME/minted" && ! -e "$HOME/launched" ]] ||
  assertion_failed 'the non-work test minted a credential or launched a proxied tool'
echo "work-proxy-class-gate-test: ok"
