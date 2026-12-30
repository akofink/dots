#!/usr/bin/env bash
# The Claude settings shared across machines, run through a links-only setup pass in a scratch HOME.
set -euo pipefail

repo=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/notes/agents/skills" "$tmp/notes/agents/guidance"
for file in global-personal.md global-work.md guidance/dev-root-personal.md guidance/dev-root-work.md; do
  printf 'guidance\n' > "$tmp/notes/agents/$file"
done
printf '# Standing directions\n' > "$tmp/notes/agents/directions.md"
for skill in $(sed -nE 's/^(common|work)_skills=\((.*)\)$/\2/p' "$repo/setup/llm.sh"); do
  mkdir -p "$tmp/notes/agents/skills/$skill"
  printf '%s\n' "$skill" > "$tmp/notes/agents/skills/$skill/SKILL.md"
done
soft='["$defaults","Bash(akagent self-update:*)","Bash(syncdots --force:*)"]'

run_links() { # <home> <class>
  env -i HOME="$1" PATH=/usr/bin:/bin DOTS_REPO="$repo" NOTES_REPO="$tmp/notes" \
    ENV_SETUP_COMPLETE=1 MACHINE_CLASS="$2" LLM_LINK_ONLY=1 /bin/bash "$repo/setup/llm.sh" >"$tmp/out" 2>&1 ||
    assertion_failed "$2 pass failed: $(<"$tmp/out")"
}
check() { # <home> <jq filter> <message>
  jq -e --argjson soft "$soft" "$2" "$1/.claude/settings.json" >/dev/null || assertion_failed "$3"
}
twice_is_stable() { # <home> <class>
  cp "$1/.claude/settings.json" "$tmp/first"
  run_links "$1" "$2"
  cmp -s "$tmp/first" "$1/.claude/settings.json" || assertion_failed "$2: a second run changed settings"
}

# A clean personal machine.
home="$tmp/clean"
mkdir -p "$home"
run_links "$home" personal
check "$home" '.disableClaudeAiConnectors == true and .syncClaudeAiSkills == false' 'clean: connectors and account skills'
check "$home" '.autoMode.soft_deny == $soft' 'clean: soft_deny'
check "$home" '.theme == "auto" and .editorMode == "vim"' 'clean: interface preferences'
twice_is_stable "$home" personal

# A personal machine with hand-set values.
home="$tmp/hand"
mkdir -p "$home/.claude"
cat > "$home/.claude/settings.json" <<'JSON'
{"model":"sonnet","alwaysThinkingEnabled":false,"disableClaudeAiConnectors":false,
 "enabledPlugins":{"typesafe@typesafe-ai":false},
 "autoMode":{"environment":["mine"],"soft_deny":["Bash(mine:*)","Bash(syncdots --force:*)"]},
 "permissions":{"ask":["Bash(mine *)"]}}
JSON
run_links "$home" personal
check "$home" '.disableClaudeAiConnectors == true and .syncClaudeAiSkills == false' 'hand: connectors and account skills'
check "$home" '.autoMode.soft_deny == ["Bash(mine:*)","Bash(syncdots --force:*)","$defaults","Bash(akagent self-update:*)"]' 'hand: soft_deny union'
check "$home" '.autoMode.environment == ["mine"] and .permissions.ask == ["Bash(mine *)"]' 'hand: other entries kept'
check "$home" '.model == "sonnet" and .alwaysThinkingEnabled == false' 'hand: unmanaged keys kept'
check "$home" '.enabledPlugins["typesafe@typesafe-ai"] == false' 'hand: the plugin choice was overridden'
twice_is_stable "$home" personal

# A work machine gets the interface preferences and nothing else from the personal set.
home="$tmp/work"
mkdir -p "$home/.claude"
printf '{"model":"mine","disableClaudeAiConnectors":false,"enabledPlugins":{"a@b":true}}\n' > "$home/.claude/settings.json"
run_links "$home" work
check "$home" '.model == "mine" and .disableClaudeAiConnectors == false and .enabledPlugins == {"a@b":true}' 'work: existing choices changed'
check "$home" '.theme == "auto" and .editorMode == "vim"' 'work: interface preferences'
check "$home" '(has("syncClaudeAiSkills") or has("autoMode") or has("effortLevel") or has("agentPushNotifEnabled") or has("skipDangerousModePermissionPrompt")) | not' \
  'work: received a personal-only setting'
twice_is_stable "$home" work

jq -e 'keys == ["editorMode","theme"]' "$repo/templates/dot_claude/interface-settings.json" >/dev/null ||
  assertion_failed 'the interface fragment reaches work machines; keep it to interface keys'
printf 'claude-settings-parity-test: ok\n'
