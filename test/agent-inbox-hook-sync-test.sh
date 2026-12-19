#!/usr/bin/env bash
# sync_claude_agent_inbox must recognize every hook it installs, including the guarded Bash hook
# (`... agent-inbox-mcp' hook;; esac`), so repeated syncs converge instead of appending copies.
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT

notes_repo="$tmpdir/notes"
adapter="$notes_repo/agents/skills/agent-orchestrator/scripts/agent-inbox-mcp"
mkdir -p "${adapter%/*}" "$tmpdir/home/.claude"
# Emits the shape of the real adapter's `config --cli claude` output.
cat > "$adapter" <<'EOF'
#!/usr/bin/env bash
s="$0"
jq -n --arg s "$s" '{mcp_config: {mcpServers: {"agent-inbox": {type: "stdio", command: $s, args: ["mcp"]}}},
  settings: {hooks: {
    SessionStart: [{matcher: "startup|resume", hooks: [{type: "command", command: "\($s) hook --deadline 43140", asyncRewake: true, timeout: 43200}]}],
    Stop: [{hooks: [{type: "command", command: "\($s) hook --deadline 43140", asyncRewake: true, timeout: 43200}]}],
    UserPromptSubmit: [{hooks: [{type: "command", command: "\($s) hook", timeout: 10}]}],
    PreToolUse: [{matcher: "mcp__agent-inbox__.*", hooks: [{type: "command", command: "\($s) hook", timeout: 10}]},
                 {matcher: "Bash", hooks: [{type: "command", timeout: 10,
                   command: "in=$(cat); case $in in *'\''\"agent_id\"'\''*) printf %s \"$in\" | \($s) hook;; esac"}]}]},
    permissions: {allow: ["mcp__agent-inbox__inbox_list"]}}}'
EOF
chmod +x "$adapter"

functions=$(awk '/^agent_inbox_adapter\(\) \{/,/^}/ { print }
  /^agent_inbox_attended_enabled\(\) \{/,/^}/ { print }
  /^sync_claude_agent_inbox\(\) \{/,/^}/ { print }' "$repo_root/setup/llm.sh")
[[ -n "$functions" ]] || assertion_failed 'could not extract sync_claude_agent_inbox'

settings="$tmpdir/home/.claude/settings.json"
printf '%s\n' '{"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "other-hook"}]}]}}' > "$settings"

sync() {
  (
    export HOME="$tmpdir/home" MACHINE_CLASS=personal
    fatal() { echo "$*" >&2; exit 1; }
    claude() { :; }
    eval "$functions"
    sync_claude_agent_inbox
  )
}

sync
sync
sync
pre=$(jq '.hooks.PreToolUse | length' "$settings")
[[ "$pre" == 3 ]] || assertion_failed "expected 3 PreToolUse groups after repeated syncs (other hook plus two managed), got $pre"
allow=$(jq '.permissions.allow | length' "$settings")
[[ "$allow" == 1 ]] || assertion_failed "expected 1 managed allow after repeated syncs, got $allow"
jq -e '[.hooks.PreToolUse[].hooks[].command] | index("other-hook")' "$settings" > /dev/null ||
  assertion_failed 'an unmanaged hook was removed'
echo 'agent-inbox hook sync converges'
