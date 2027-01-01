#!/usr/bin/env bash
# sync_claude_card_check installs the notes card check where it applies and removes it on work hosts or when off.
set -euo pipefail
repo_root=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

eval "$(awk '$0 == "sync_claude_card_check() {" { p = 1 } p { print } p && /^}/ { exit }' "$repo_root/setup/llm.sh")"
warn() { echo "warn: $*" >&2; }

export HOME="$tmp/home" notes_repo="$tmp/notes"
mkdir -p "$HOME/.claude" "$notes_repo/agents/skills/operator-cards"
printf '%s\n' 'import sys' 'print(sys.argv[1])' > "$notes_repo/agents/skills/operator-cards/card-check.py"

expect() {
  local got
  got=$(sync_claude_card_check)
  [[ "$got" == "$1" ]] || { echo "expected '$1', got '$got' ($2)" >&2; exit 1; }
}

unset DOTS_CARD_CHECK DOTS_MACHINE_ENV_FILE
MACHINE_CLASS=personal expect install personal
MACHINE_CLASS=work expect remove work
DOTS_CARD_CHECK=0 MACHINE_CLASS=personal expect remove off
printf 'DOTS_CARD_CHECK=0\n' > "$tmp/machine.env"
DOTS_MACHINE_ENV_FILE="$tmp/machine.env" MACHINE_CLASS=personal expect remove machine-env
rm -r "$notes_repo/agents"
MACHINE_CLASS=personal expect '' no-script
