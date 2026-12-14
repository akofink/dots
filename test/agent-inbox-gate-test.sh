#!/usr/bin/env bash
# Work hosts are hookless: agent_inbox_attended_enabled must be false for MACHINE_CLASS=work.
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT

notes_repo="$tmpdir/notes"
adapter="$notes_repo/agents/skills/agent-orchestrator/scripts/agent-inbox-mcp"
mkdir -p "${adapter%/*}" "$tmpdir/home"
printf '#!/bin/sh\n' > "$adapter"
chmod +x "$adapter"

functions=$(awk '/^agent_inbox_adapter\(\) \{/,/^}/ { print } /^agent_inbox_attended_enabled\(\) \{/,/^}/ { print }' "$repo_root/setup/llm.sh")
[[ -n "$functions" ]] || assertion_failed 'could not extract the agent inbox gate'

enabled() {
  (export HOME="$tmpdir/home" MACHINE_CLASS="$1"; eval "$functions"; agent_inbox_attended_enabled)
}

enabled personal
if enabled work; then
  echo 'agent-inbox hooks must stay disabled on work hosts' >&2
  exit 1
fi
(unset MACHINE_CLASS; export HOME="$tmpdir/home"; eval "$functions"; agent_inbox_attended_enabled)
echo 'agent-inbox MACHINE_CLASS gate passed'
