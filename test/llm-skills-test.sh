#!/usr/bin/env bash

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT

notes_repo="$tmpdir/notes"
home="$tmpdir/home"
mkdir -p "$notes_repo/agents/skills" "$notes_repo/agents/guidance" "$notes_repo/agents/pi-extensions" "$home/dev" "$home/.claude" "$home/.pi/agent"
# Seeds rules the retired liaison-relay helper used to add; setup must converge them away.
printf '{"theme":"light","permissions":{"allow":["Bash(git status *)","Bash(liaison-relay *)","Bash(~/.local/bin/liaison-relay *)","Bash(~/.claude/skills/agent-liaison/scripts/liaison-relay *)"]},"sandbox":{"excludedCommands":["liaison-relay *","~/.local/bin/liaison-relay *"]}}\n' > "$home/.claude/settings.json"
printf '{"customPiSetting":"preserve-me","packages":["npm:pi-mcp-adapter","git:github.com/Helmi/pi-event-monitor@v0.1.0",{"source":"npm:other","extensions":[]}]}\n' > "$home/.pi/agent/settings.json"
# Setup must leave independently managed personal executables alone and must
# never invoke op while configuring either machine role.
mkdir -p "$home/.local/bin"
printf '#!/bin/sh\ntouch "$HOME/op-invoked"\nexit 97\n' > "$home/.local/bin/op"
chmod +x "$home/.local/bin/op"
cp "$home/.local/bin/op" "$tmpdir/op-original"
export PATH="$home/.local/bin:$PATH"
printf 'global instructions\n' > "$notes_repo/agents/global-personal.md"
printf 'work instructions\n' > "$notes_repo/agents/global-work.md"
printf 'agent instructions\n' > "$notes_repo/agents/global-agent.md"
printf '# Standing directions\n\n## d-all123\n\n- scope: everywhere\n- text: Verify changes before delivery.\n' > "$notes_repo/agents/directions.md"
printf 'personal development guidance\n' > "$notes_repo/agents/guidance/dev-root-personal.md"
printf 'work development guidance\n' > "$notes_repo/agents/guidance/dev-root-work.md"
printf 'export default function () {}\n' > "$notes_repo/agents/pi-extensions/disable-animations.ts"
printf 'export default function () {}\n' > "$notes_repo/agents/pi-extensions/pi-event-monitor.ts"
mkdir -p "$notes_repo/agents/pi-agents"
printf 'bounded profile\n' > "$notes_repo/agents/pi-agents/bounded-investigator.md"

common_skills=(agent-feedback-guidance akagent operator-cards agent-orchestrator coding-workflow delegating-work durable-work-notes pr-and-issue-rules pr-review quota-axi skills-via-dots-notes task-self-cleanup tmux)
work_skills=(atlas-updates bbc-conversion-cohort-ops confluence-work-blog creating-switcheroo-gates elbow-pits-oncall email-pr-review-triage frontend-engineer-roster jira-ticket-authoring preprod-asap-testing querying-bbc-core-reporting-db reading-non-hello-jira sfx-token-refresh slack-mcp work-agent-orchestrator work-coding-workflow work-identity work-investigation-tools work-pr-review)
# Use a real retired skill source so an accidental surviving symlink cannot
# pass an absence check merely because its target is missing.
for skill_name in "${common_skills[@]}" "${work_skills[@]}" managing-1password-cli; do
  mkdir -p "$notes_repo/agents/skills/$skill_name"
  printf '%s\n' "$skill_name" > "$notes_repo/agents/skills/$skill_name/SKILL.md"
done
# The manifests setup selects from; the retired skill has none.
for skill_name in "${common_skills[@]}"; do
  printf '{"id":"%s","machines":["personal","work","agent"],"starts_off":false}\n' "$skill_name" > "$notes_repo/agents/skills/$skill_name/runbook.json"
done
for skill_name in "${work_skills[@]}"; do
  printf '{"id":"%s","machines":["work"],"starts_off":false}\n' "$skill_name" > "$notes_repo/agents/skills/$skill_name/runbook.json"
done
helper_scripts=(agent-orchestrator/scripts/wake-orchestrator)
for helper in "${helper_scripts[@]}"; do
  mkdir -p "$notes_repo/agents/skills/${helper%/*}"
  printf '#!/bin/sh\n' > "$notes_repo/agents/skills/$helper"
done
# The retired liaison-relay helper's rules must stay gone and user rules must survive.
assert_retired_rules() {
  local settings="$home/.claude/settings.json"
  test "$(jq -r '.permissions.allow[0]' "$settings")" = 'Bash(git status *)'
  test "$(jq '[.permissions.allow[] | select(test("liaison"))] | length' "$settings")" = 0
  test "$(jq '[.permissions.allow[] | select(test("send-keys|^Bash\\(tmux"))] | length' "$settings")" = 0
}

# A host-local blanket allow that setup must retire.
mkdir -p "$home/.codex/rules"
printf 'prefix_rule(pattern=["%s"], decision="allow")\n' command ps > "$home/.codex/rules/default.rules"

obsolete_skill_roots=(
  .agents/skills
  .claude/skills
  .codex/skills
 
  .pi/skills
  .pi/agent/skills
  .rovodev/skills
  dev/.rovodev/skills
)
for skill_root in "${obsolete_skill_roots[@]}"; do
  mkdir -p "$home/$skill_root/no-mistakes.old.260706081004"
  printf 'my own skill\n' > "$home/$skill_root/no-mistakes.old.260706081004/SKILL.md"
  ln -s "$notes_repo/agents/skills/no-mistakes" "$home/$skill_root/no-mistakes"
  ln -s "$repo_root/templates/no-mistakes" "$home/$skill_root/no-mistakes.dots"
  ln -s "$tmpdir/elsewhere" "$home/$skill_root/no-mistakes.theirs"
done
for skill_root in .agents/skills .claude/skills .codex/skills .pi/agent/skills .rovodev/skills dev/.rovodev/skills; do
  ln -s "$notes_repo/agents/skills/herdr" "$home/$skill_root/herdr"
  ln -s "$notes_repo/agents/skills/managing-1password-cli" "$home/$skill_root/managing-1password-cli"
  # Dangling on purpose: the retired skill's source no longer exists in the notes repo.
  ln -s "$notes_repo/agents/skills/agent-liaison" "$home/$skill_root/agent-liaison"
done
for retired_helper in liaison-relay liaison-replace; do
  ln -sf "$notes_repo/agents/skills/agent-liaison/scripts/$retired_helper" "$home/.local/bin/$retired_helper"
done

# The retired test-writer agent's link goes, dangling because the notes repo no longer has its target.
agent_link="$home/.claude/agents/test-writer.md"
mkdir -p "${agent_link%/*}"
ln -s "$notes_repo/agents/claude/test-writer.md" "$agent_link"

run_setup() {
  env \
    HOME="$home" \
    DOTS_REPO="$repo_root" \
    NOTES_REPO="$notes_repo" \
    ENV_SETUP_COMPLETE=1 \
    MACHINE_CLASS=personal \
    LLM_LINK_ONLY=1 \
    bash "$repo_root/setup/llm.sh"
}

run_verify() {
  env \
    HOME="$home" \
    DOTS_REPO="$repo_root" \
    NOTES_REPO="$notes_repo" \
    ENV_SETUP_COMPLETE=1 \
    MACHINE_CLASS=personal \
    "$repo_root/bin/verify-llm-skills.sh"
}

run_setup
test ! -L "$agent_link"
test -d "${agent_link%/*}"
# A link elsewhere and a real file of that name are the user's own.
ln -s "$tmpdir/elsewhere" "$agent_link"
run_setup
test "$(readlink "$agent_link")" = "$tmpdir/elsewhere"
rm "$agent_link"
printf 'my own agent\n' > "$agent_link"
run_setup
test "$(cat "$agent_link")" = 'my own agent'
rm "$agent_link"
ln -s "$notes_repo/agents/claude/test-writer.md" "$agent_link"
test "$(cat "$home/.codex/rules/default.rules")" = 'prefix_rule(pattern=["ps"], decision="allow")'
run_verify
# An earlier setup's ~/dev/CLAUDE.md pointer is removed on the next run.
ln -s "$home/dev/AGENTS.md" "$home/dev/CLAUDE.md"
printf '\nUpdated global guidance.\n' >> "$notes_repo/agents/global-personal.md"
printf '\n## d-new123\n\n- scope: personal\n- text: Restart at a natural pause.\n' >> "$notes_repo/agents/directions.md"
run_setup
test ! -L "$home/dev/CLAUDE.md"
grep -Fq 'Updated global guidance.' "$home/.agents/AGENTS.md"
grep -Fq 'Restart at a natural pause.' "$home/.agents/AGENTS.md"
for instruction in .agents/AGENTS.md .claude/CLAUDE.md .codex/AGENTS.md .pi/agent/AGENTS.md; do
  test "$(readlink "$home/$instruction")" = "$home/.config/dots/agents/global-personal.md"
  grep -Fq 'Verify changes before delivery.' "$home/$instruction"
done
test ! -e "$home/.codex/rules/work.rules"
cmp "$tmpdir/op-original" "$home/.local/bin/op"
test ! -e "$home/op-invoked"

for skill_root in .agents/skills .claude/skills .codex/skills .pi/agent/skills .rovodev/skills dev/.rovodev/skills; do
  test ! -L "$home/$skill_root/herdr"
  test ! -L "$home/$skill_root/managing-1password-cli"
  test ! -e "$home/$skill_root/managing-1password-cli"
  test ! -L "$home/$skill_root/agent-liaison"
done
for retired_helper in liaison-relay liaison-replace; do
  test ! -L "$home/.local/bin/$retired_helper"
done

for skill_root in "${obsolete_skill_roots[@]}"; do
  test ! -L "$home/$skill_root/no-mistakes"
  test ! -L "$home/$skill_root/no-mistakes.dots"
  # Only links into dots' own places are removed; anything else stays.
  test -f "$home/$skill_root/no-mistakes.old.260706081004/SKILL.md"
  test -L "$home/$skill_root/no-mistakes.theirs"
done

test "$(readlink "$home/dev/AGENTS.md")" = "$notes_repo/agents/guidance/dev-root-personal.md"
test ! -e "$home/dev/CLAUDE.md" && test ! -L "$home/dev/CLAUDE.md"
printf 'hand-written\n' > "$home/dev/CLAUDE.md"
run_setup
test "$(cat "$home/dev/CLAUDE.md")" = hand-written
rm "$home/dev/CLAUDE.md"
# Links to the retired guidance files are removed; a link elsewhere and a real file of that name stay.
for retired_guidance in "AGENTS.bbc-core.md bitbucket-core.md" "AGENTS.dss.md dss.md"; do
  read -r link_name source_name <<< "$retired_guidance"
  ln -s "$notes_repo/agents/guidance/$source_name" "$home/dev/$link_name"
  run_setup
  test ! -L "$home/dev/$link_name"
  ln -s "$tmpdir/elsewhere" "$home/dev/$link_name"
  run_setup
  test "$(readlink "$home/dev/$link_name")" = "$tmpdir/elsewhere"
  rm "$home/dev/$link_name"
  printf 'my own guidance\n' > "$home/dev/$link_name"
  run_setup
  test "$(cat "$home/dev/$link_name")" = 'my own guidance'
  rm "$home/dev/$link_name"
done
test "$(jq -r .autoMemoryEnabled "$home/.claude/settings.json")" = false
test "$(jq -r .permissions.defaultMode "$home/.claude/settings.json")" = auto
test "$(jq -r .theme "$home/.claude/settings.json")" = auto
assert_retired_rules
for helper in "${helper_scripts[@]}"; do
  test "$(readlink "$home/.local/bin/${helper##*/}")" = "$notes_repo/agents/skills/$helper"
done
test "$(jq -r .customPiSetting "$home/.pi/agent/settings.json")" = preserve-me
jq -e '.packages == ["npm:pi-mcp-adapter",{"source":"npm:other","extensions":[]}]' "$home/.pi/agent/settings.json" >/dev/null
test "$(readlink "$home/.pi/agent/AGENTS.md")" = "$home/.config/dots/agents/global-personal.md"
test "$(readlink "$home/.pi/agent/extensions/disable-animations.ts")" = "$notes_repo/agents/pi-extensions/disable-animations.ts"
test "$(readlink "$home/.pi/agent/extensions/pi-event-monitor.ts")" = "$notes_repo/agents/pi-extensions/pi-event-monitor.ts"
test "$(readlink "$home/.pi/agent/agents/bounded-investigator.md")" = "$notes_repo/agents/pi-agents/bounded-investigator.md"
test "$(jq -r .maxConcurrent "$home/.pi/agent/subagents.json")" = 4
test "$(jq -r .defaultMaxTurns "$home/.pi/agent/subagents.json")" = 30
test "$(jq -r .midRunUpdates "$home/.pi/agent/subagents.json")" = false
jq -e '.excludedExtensionPackages | index("npm:@gotgenes/pi-subagents@23.4.0")' "$home/.pi/agent/subagents.json" >/dev/null
# The old seeded limits are raised, keeping other keys; the custom value below stays.
printf '{"maxConcurrent":2,"defaultMaxTurns":12,"customSetting":"preserve-me"}\n' > "$home/.pi/agent/subagents.json"
run_setup
jq -e '. == {maxConcurrent:4, defaultMaxTurns:30, customSetting:"preserve-me"}' "$home/.pi/agent/subagents.json" >/dev/null
printf '{"maxConcurrent":7,"customSetting":"preserve-me"}\n' > "$home/.pi/agent/subagents.json"

for skill_root in .agents/skills .claude/skills .codex/skills .pi/agent/skills .rovodev/skills dev/.rovodev/skills; do
  ln -s "$notes_repo/agents/skills/managing-1password-cli" "$home/$skill_root/managing-1password-cli"
  # Dangling on purpose: the retired skill's source no longer exists in the notes repo.
  ln -s "$notes_repo/agents/skills/agent-liaison" "$home/$skill_root/agent-liaison"
done
for retired_helper in liaison-relay liaison-replace; do
  ln -sf "$notes_repo/agents/skills/agent-liaison/scripts/$retired_helper" "$home/.local/bin/$retired_helper"
done

mkdir -p "$home/.agents/skills/twg" "$home/.agents/skills/twg-jira" "$home/.agents/skills/unrelated-skill"
printf 'current TWG root skill\n' > "$home/.agents/skills/twg/SKILL.md"
printf '{"installedVersion":"1.3.5","binaryPath":"/usr/local/bin/twg"}\n' > "$home/.agents/skills/twg/.twg-install.json"
printf 'current TWG Jira skill\n' > "$home/.agents/skills/twg-jira/SKILL.md"
printf '{"installedVersion":"1.3.5","binaryPath":"/usr/local/bin/twg"}\n' > "$home/.agents/skills/twg-jira/.twg-install.json"
printf 'unrelated global skill\n' > "$home/.agents/skills/unrelated-skill/SKILL.md"
mkdir -p "$home/.local/share/rovo/current/twg/skills/twg"
printf 'preserved legacy vendor source\n' > "$home/.local/share/rovo/current/twg/skills/twg/SKILL.md"
ln -s "$home/.local/share/rovo/current/twg/skills/twg" "$home/.codex/skills/twg"
ln -s "$home/.local/share/rovo/current/twg/skills/twg" "$home/.pi/agent/skills/twg-old"

ln -s "$notes_repo/agents/claude/test-writer.md" "$agent_link"

# Existing model preferences survive a role change.
mkdir -p "$home/.codex"
printf 'model = "previous-model"\n' > "$home/.codex/config.toml"

# An earlier setup linked these; notes no longer has their targets.
mkdir -p "$home/dev"
ln -s "$notes_repo/agents/guidance/bitbucket-core.md" "$home/dev/AGENTS.bbc-core.md"
printf 'my own guidance\n' > "$home/dev/AGENTS.dss.md"

env \
  HOME="$home" \
  DOTS_REPO="$repo_root" \
  NOTES_REPO="$notes_repo" \
  ENV_SETUP_COMPLETE=1 \
  MACHINE_CLASS=work \
  LLM_LINK_ONLY=1 \
  bash "$repo_root/setup/llm.sh"

cmp "$tmpdir/op-original" "$home/.local/bin/op"
test ! -e "$home/op-invoked"
for instruction in .agents/AGENTS.md .claude/CLAUDE.md .codex/AGENTS.md .pi/agent/AGENTS.md .rovodev/AGENTS.md .rovo/AGENTS.md; do
  test "$(readlink "$home/$instruction")" = "$home/.config/dots/agents/global-work.md"
  grep -Fq 'work instructions' "$home/$instruction"
done
cmp -s "$repo_root/templates/dot_codex/rules/work.rules" "$home/.codex/rules/work.rules"
jq -e 'has("apiKeyHelper") or has("model") or (.env.ANTHROPIC_BASE_URL? != null) | not' \
  "$home/.claude/settings.json" >/dev/null
test "$(cat "$home/.codex/config.toml")" = 'model = "previous-model"'
jq -e '.sandbox.excludedCommands | index("tmux *")' "$home/.claude/settings.json" >/dev/null
jq -e '(.sandbox.excludedCommands | index("liaison-relay *")) == null' "$home/.claude/settings.json" >/dev/null
jq -e '.sandbox.filesystem.allowWrite | index("~/dev")' "$home/.claude/settings.json" >/dev/null
test "$(readlink "$home/dev/AGENTS.md")" = "$notes_repo/agents/guidance/dev-root-work.md"
test ! -e "$home/dev/CLAUDE.md" && test ! -L "$home/dev/CLAUDE.md"
test ! -L "$home/dev/AGENTS.bbc-core.md"
test "$(cat "$home/dev/AGENTS.dss.md")" = 'my own guidance'
rm "$home/dev/AGENTS.dss.md"
ln -s "$notes_repo/agents/guidance/dss.md" "$home/dev/AGENTS.dss.md"
test "$(readlink "$home/.pi/agent/skills/work-identity")" = "$notes_repo/agents/skills/work-identity"
for skill_root in .claude/skills .codex/skills .pi/agent/skills; do
  test "$(readlink "$home/$skill_root/twg")" = "$home/.agents/skills/twg"
  test "$(readlink "$home/$skill_root/twg-jira")" = "$home/.agents/skills/twg-jira"
  cmp -s "$home/.agents/skills/twg/SKILL.md" "$home/$skill_root/twg/SKILL.md"
  cmp -s "$home/.agents/skills/twg/.twg-install.json" "$home/$skill_root/twg/.twg-install.json"
  cmp -s "$home/.agents/skills/twg-jira/.twg-install.json" "$home/$skill_root/twg-jira/.twg-install.json"
  test ! -e "$home/$skill_root/unrelated-skill"
done
test ! -L "$home/.pi/agent/skills/twg-old"
test ! -L "$home/.agents/skills/twg"
test -f "$home/.agents/skills/twg/SKILL.md"
test "$(cat "$home/.local/share/rovo/current/twg/skills/twg/SKILL.md")" = 'preserved legacy vendor source'
for skill_root in .agents/skills .claude/skills .codex/skills .pi/agent/skills .rovodev/skills dev/.rovodev/skills; do
  test ! -L "$home/$skill_root/managing-1password-cli"
  test ! -e "$home/$skill_root/managing-1password-cli"
  test ! -L "$home/$skill_root/agent-liaison"
done
for retired_helper in liaison-relay liaison-replace; do
  test ! -L "$home/.local/bin/$retired_helper"
done
for root in .agents/skills .claude/skills .codex/skills .pi/agent/skills .rovodev/skills dev/.rovodev/skills; do
  for skill in frontend-engineer-roster sfx-token-refresh work-investigation-tools work-agent-orchestrator work-coding-workflow work-pr-review; do
    test "$(readlink "$home/$root/$skill")" = "$notes_repo/agents/skills/$skill"
  done
done

mkdir -p "$home/.rovodev"
env NOTES_REPO="$notes_repo" envsubst '$NOTES_REPO' < \
  "$repo_root/templates/dot_rovodev/config.yml" > "$home/.rovodev/config.yml"

env \
  HOME="$home" \
  DOTS_REPO="$repo_root" \
  NOTES_REPO="$notes_repo" \
  ENV_SETUP_COMPLETE=1 \
  MACHINE_CLASS=personal \
  LLM_LINK_ONLY=1 \
  bash "$repo_root/setup/llm.sh"

test ! -e "$home/.codex/rules/work.rules"
test "$(jq -c .sandbox "$home/.claude/settings.json")" = null
test "$(jq -r .theme "$home/.claude/settings.json")" = auto
assert_retired_rules
test ! -L "$home/dev/AGENTS.bbc-core.md"
test ! -L "$home/dev/AGENTS.dss.md"
test ! -e "$home/.rovodev/AGENTS.md"
test ! -e "$home/.rovodev/config.yml"
test ! -e "$home/.agents/skills/atlas-updates"
test ! -e "$home/.pi/agent/skills/work-identity"
for skill_root in .claude/skills .codex/skills .pi/agent/skills; do
  test ! -e "$home/$skill_root/twg"
  test ! -e "$home/$skill_root/twg-jira"
done
test ! -L "$home/.pi/agent/skills/twg-old"
for root in .agents/skills .claude/skills .codex/skills .pi/agent/skills .rovodev/skills dev/.rovodev/skills; do
  for skill in frontend-engineer-roster sfx-token-refresh work-investigation-tools work-agent-orchestrator work-coding-workflow work-pr-review; do
    test ! -L "$home/$root/$skill"
    test ! -e "$home/$root/$skill"
  done
done
test ! -L "$agent_link"
test "$(readlink "$home/.pi/agent/AGENTS.md")" = "$home/.config/dots/agents/global-personal.md"
test "$(readlink "$home/.pi/agent/extensions/disable-animations.ts")" = "$notes_repo/agents/pi-extensions/disable-animations.ts"
test "$(readlink "$home/.pi/agent/extensions/pi-event-monitor.ts")" = "$notes_repo/agents/pi-extensions/pi-event-monitor.ts"

test "$(readlink "$home/.pi/agent/agents/bounded-investigator.md")" = "$notes_repo/agents/pi-agents/bounded-investigator.md"
test "$(jq -r .maxConcurrent "$home/.pi/agent/subagents.json")" = 7
test "$(jq -r .customSetting "$home/.pi/agent/subagents.json")" = preserve-me

# A link-only run (syncdots) also removes the filtered, object form of the entry.
jq '.packages += [{"source":"git:github.com/Helmi/pi-event-monitor@v0.1.0","extensions":[]}]' \
  "$home/.pi/agent/settings.json" > "$tmpdir/pi-settings.json"
cp "$tmpdir/pi-settings.json" "$home/.pi/agent/settings.json"
env HOME="$home" DOTS_REPO="$repo_root" NOTES_REPO="$notes_repo" ENV_SETUP_COMPLETE=1 \
  MACHINE_CLASS=personal LLM_LINK_ONLY=1 bash "$repo_root/setup/llm.sh"
jq -e '.packages == ["npm:pi-mcp-adapter",{"source":"npm:other","extensions":[]}]' "$home/.pi/agent/settings.json" >/dev/null

env HOME="$home" DOTS_REPO="$repo_root" NOTES_REPO="$notes_repo" ENV_SETUP_COMPLETE=1 \
  MACHINE_CLASS=agent LLM_LINK_ONLY=1 bash "$repo_root/setup/llm.sh"
for instruction in .agents/AGENTS.md .claude/CLAUDE.md .codex/AGENTS.md .pi/agent/AGENTS.md; do
  test "$(readlink "$home/$instruction")" = "$home/.config/dots/agents/global-agent.md"
  grep -Fq 'agent instructions' "$home/$instruction"
done
echo 'role switch cleanup and Pi profile/settings preservation passed'

python3 - "$repo_root/setup/llm.sh" <<'PY'
from pathlib import Path
import sys

setup = Path(sys.argv[1]).read_text()
expected = '''  if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
    echo "→ Installing upstream unslop skill..."
    install_agent_skill "unslop" "$HOME/.agents/skills/unslop" mshumer/unslop --skill unslop --universal || true
  fi
'''
if expected not in setup:
    raise SystemExit("unslop must use the upstream source with global-universal install inside the work-only setup branch")
PY

rm "$home/.pi/agent/skills/akagent"
if run_verify >"$tmpdir/verify-output" 2>&1; then
  echo 'verification unexpectedly passed with a missing configured skill' >&2
  exit 1
fi

if ! grep -Fq 'Configured agent skill link is missing' "$tmpdir/verify-output"; then
  echo 'verification did not report the missing configured skill' >&2
  cat "$tmpdir/verify-output" >&2
  exit 1
fi

run_setup
run_verify
jq -e 'has("model") | not' "$home/.claude/settings.json" >/dev/null
test "$(cat "$home/.codex/config.toml")" = 'model = "previous-model"'

rm "$home/.claude/settings.json"
run_setup
test "$(jq -r .autoMemoryEnabled "$home/.claude/settings.json")" = false
test "$(jq -r .permissions.defaultMode "$home/.claude/settings.json")" = auto
# Personal hosts get exactly the personal fragment's allow rules.
test "$(jq -c .permissions.allow "$home/.claude/settings.json")" = "$(jq -c .permissions.allow "$repo_root/templates/dot_claude/personal-settings.json")"
test "$(jq -c .permissions.deny "$home/.claude/settings.json")" = "$(jq -c .permissions.deny "$repo_root/templates/dot_claude/personal-settings.json")"

# And the repeated-call notice hooks, which exit silently in a session without a parent route.
for event in PostToolUse PostToolUseFailure; do
  command=$(jq -er --arg e "$event" '[.hooks[$e][].hooks[].command | select(contains("/repeat-call-notice"))] | if length == 1 then .[0] else error("expected one hook") end' "$home/.claude/settings.json")
  test -z "$(env -u AGENT_INBOX_PARENT_ADDRESS sh -c "$command" < /dev/null 2>&1)"
done

# And the guidance-change notice hooks, which exit silently where the notes script is absent.
for event in SessionStart UserPromptSubmit PostToolUse; do
  command=$(jq -er --arg e "$event" '[.hooks[$e][].hooks[].command | select(contains("/guidance-change-notice"))] | if length == 1 then .[0] else error("expected one hook") end' "$home/.claude/settings.json")
  test -z "$(HOME="$home/no-skills" sh -c "$command" < /dev/null 2>&1)"
done

# A resumed session keeps its notice baseline: SessionStart records it only at startup and /clear,
# and the matcher-less entry an earlier sync added is replaced, not kept beside it.
settings="$home/.claude/settings.json"
notices='[.hooks.SessionStart[] | select(.hooks[].command | contains("/guidance-change-notice")) | .matcher]'
jq '(.hooks.SessionStart[] | select(.hooks[].command | contains("/guidance-change-notice"))) |= del(.matcher)' \
  "$settings" > "$tmpdir/settings-old" && cp "$tmpdir/settings-old" "$settings"
run_setup
test "$(jq -c "$notices" "$settings")" = '["startup|clear"]'

# The time line is one line of US Eastern; it and the pending-inbox notice stay off in cloud sessions.
command=$(jq -er '[.hooks.UserPromptSubmit[].hooks[].command | select(contains("Current time"))] | if length == 1 then .[0] else error("expected one hook") end' "$settings")
env -u CLAUDE_CODE_REMOTE sh -c "$command" | grep -Ex 'Current time: [A-Z][a-z]{2} [A-Z][a-z]{2} [0-9]{1,2}, [0-9]{4} [0-9]{1,2}:[0-9]{2} [AP]M E[SD]T \(US Eastern\)' >/dev/null
test -z "$(CLAUDE_CODE_REMOTE=true sh -c "$command")"
command=$(jq -er '[.hooks.PostToolUse[].hooks[].command | select(contains("/inbox-pending-notice"))] | if length == 1 then .[0] else error("expected one hook") end' "$settings")
mkdir -p "$tmpdir/pending-home/.claude/skills/agent-orchestrator/scripts"
printf '#!/bin/sh\necho ran\n' > "$tmpdir/pending-home/.claude/skills/agent-orchestrator/scripts/inbox-pending-notice"
chmod +x "$tmpdir/pending-home/.claude/skills/agent-orchestrator/scripts/inbox-pending-notice"
test "$(env -u CLAUDE_CODE_REMOTE HOME="$tmpdir/pending-home" sh -c "$command")" = ran
test -z "$(CLAUDE_CODE_REMOTE=true HOME="$tmpdir/pending-home" sh -c "$command")"
test -z "$(HOME="$home/no-skills" sh -c "$command" 2>&1)"

# Codex gets the same notice from hooks appended to its hooks.json: existing hooks keep their position
# (Codex keys hook trust by position), no trust is written, and work hosts are left alone.
codex_hooks="$home/.codex/hooks.json"
printf '{"hooks":{"UserPromptSubmit":[{"hooks":[{"type":"command","command":"keep-me"}]}]}}\n' > "$codex_hooks"
cp "$codex_hooks" "$tmpdir/codex-hooks-original"
env HOME="$home" DOTS_REPO="$repo_root" NOTES_REPO="$notes_repo" ENV_SETUP_COMPLETE=1 \
  MACHINE_CLASS=work LLM_LINK_ONLY=1 bash "$repo_root/setup/llm.sh"
cmp "$tmpdir/codex-hooks-original" "$codex_hooks"
run_setup
cp "$codex_hooks" "$tmpdir/codex-hooks-once"
run_setup
cmp "$tmpdir/codex-hooks-once" "$codex_hooks"
test "$(jq -r '.hooks.UserPromptSubmit[0].hooks[0].command' "$codex_hooks")" = keep-me
test "$(jq -r '.hooks.SessionStart[-1].matcher' "$codex_hooks")" = 'startup|clear'
grep -q trusted_hash "$home/.codex/config.toml" && exit 1
stub_home="$tmpdir/codex-notice-home"
mkdir -p "$stub_home/.codex/skills/agent-orchestrator/scripts"
printf '#!/bin/sh\ncat\n' > "$stub_home/.codex/skills/agent-orchestrator/scripts/guidance-change-notice"
chmod +x "$stub_home/.codex/skills/agent-orchestrator/scripts/guidance-change-notice"
for event in SessionStart UserPromptSubmit; do
  command=$(jq -er --arg e "$event" '[.hooks[$e][].hooks[].command | select(contains("/guidance-change-notice"))] | if length == 1 then .[0] else error("expected one hook") end' "$codex_hooks")
  payload="{\"session_id\":\"unit\",\"hook_event_name\":\"$event\"}"
  test "$(printf '%s' "$payload" | HOME="$stub_home" sh -c "$command")" = "$payload"
  test -z "$(HOME="$home/no-skills" sh -c "$command" < /dev/null 2>&1)"
done
# Codex also gets the pending-inbox notice. Its command leaves the shell that Codex runs it from as the script's
# parent's place, passes `codex`, and stays quiet in Codex cloud sessions and where the script is absent.
command=$(jq -er '[.hooks.PostToolUse[].hooks[].command | select(contains("/inbox-pending-notice"))] | if length == 1 then .[0] else error("expected one hook") end' "$codex_hooks")
mkdir -p "$stub_home/.codex/skills/agent-orchestrator/scripts"
printf '#!/bin/sh\necho "$1 $PPID"\n' > "$stub_home/.codex/skills/agent-orchestrator/scripts/inbox-pending-notice"
chmod +x "$stub_home/.codex/skills/agent-orchestrator/scripts/inbox-pending-notice"
for shell in sh bash zsh; do
  command -v "$shell" >/dev/null || continue
  # The outer sh prints its own PID and stays the parent of the login shell, standing in for Codex.
  output=$(env -u CODEX_ENVIRONMENT_ID HOME="$stub_home" sh -c 'echo "$$"; "$0" -lc "$1"; true' "$shell" "$command")
  test "$(sed -n 2p <<<"$output")" = "codex $(sed -n 1p <<<"$output")"
done
test -z "$(CODEX_ENVIRONMENT_ID=cloud HOME="$stub_home" sh -c "$command")"
test -z "$(HOME="$home/no-skills" sh -c "$command" 2>&1)"
mv "$codex_hooks" "$tmpdir/codex-hooks-elsewhere"
cp "$tmpdir/codex-hooks-original" "$tmpdir/codex-hooks-target"
ln -s "$tmpdir/codex-hooks-target" "$codex_hooks"
run_setup
test -L "$codex_hooks"
cmp "$tmpdir/codex-hooks-original" "$tmpdir/codex-hooks-target"
rm "$codex_hooks"

mv "$notes_repo/agents/global-personal.md" "$notes_repo/agents/global-personal.missing"
run_setup
for instruction in .agents/AGENTS.md .claude/CLAUDE.md .codex/AGENTS.md .pi/agent/AGENTS.md; do
  test ! -L "$home/$instruction"
done
