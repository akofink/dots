#!/usr/bin/env bash

# Copy selected common skills and Windows-specific global guidance into native
# Windows Claude/Codex config. Run inside WSL; do not link WSL config directories.
set -euo pipefail

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
dots_repo=$(cd -- "$script_dir/.." && pwd)
notes_repo=${NOTES_REPO:-"$HOME/dev/repos/notes"}
windows_home=${WINDOWS_HOME:-}
# shellcheck source=setup/home-guard.sh
source "$script_dir/home-guard.sh"
dots_home_guard "$dots_repo"
# The backup helpers of the other setup scripts. This script needs none of env.sh.
export DOTS_REPO=$dots_repo
unset UTIL_SETUP_COMPLETE
# shellcheck source=setup/util.sh
ENV_SETUP_COMPLETE=1 source "$script_dir/util.sh"

if [[ -z "$windows_home" ]]; then
  echo 'Set WINDOWS_HOME to the Windows home path (for example C:\\Users\\name).' >&2
  exit 2
fi
if ! command -v wslpath >/dev/null 2>&1; then
  echo 'This setup must run inside WSL with wslpath available.' >&2
  exit 2
fi
if [[ ! -d "$notes_repo/agents/skills" ]]; then
  echo "Canonical skills directory not found: $notes_repo/agents/skills" >&2
  exit 1
fi

windows_home_linux=$(wslpath -u "$windows_home")
: "${windows_home_linux:?wslpath returned an empty Windows home path}"
claude_config="$windows_home_linux/.claude"
codex_config="$windows_home_linux/.codex"
mkdir -p "$claude_config/skills" "$codex_config/skills"

# Keep this list intentionally explicit. Personal-only sandustry-play is not
# distributed to work machines, even if it later appears in the notes repo.
common_skills=(
  operator-cards
  agent-feedback-guidance
  akagent
  agent-orchestrator
  coding-workflow
  durable-work-notes
  pr-review
  quota-axi
  skills-via-dots-notes
  task-self-cleanup
  tmux
)
for skill in "${common_skills[@]}"; do
  source="$notes_repo/agents/skills/$skill"
  [[ -f "$source/SKILL.md" ]] || { echo "Missing canonical skill: $source/SKILL.md" >&2; exit 1; }
  for skill_root in "$claude_config/skills" "$codex_config/skills"; do
    destination="$skill_root/$skill"
    if [[ -e "$destination" || -L "$destination" ]]; then
      [[ ! -L "$destination" ]] && diff -qr -- "$source" "$destination" >/dev/null 2>&1 && continue
      move_to_backup "$destination"
    fi
    mkdir -p "$destination"
    cp -RL -- "$source/." "$destination/"
  done
done

guidance="$dots_repo/templates/windows-home/CLAUDE.md"
for destination in "$claude_config/CLAUDE.md" "$codex_config/AGENTS.md"; do
  if [[ -e "$destination" || -L "$destination" ]]; then
    [[ ! -L "$destination" ]] && cmp -s "$guidance" "$destination" && continue
    backup_destination_if_needed "$destination"
  fi
  cp -- "$guidance" "$destination"
done
# The hook installer rewrites these in place, and merges into hooks.json, so each stays where it is.
for destination in "$codex_config/hooks.json" "$codex_config/hooks/tmux-agent-state.py"; do
  [[ -f "$destination" ]] || continue
  cmp -s "$dots_repo/tmux-agent-signals/codex.py" "$destination" && continue
  current=$(mktemp)
  cp -- "$destination" "$current"
  backup_destination_if_needed "$destination"
  [[ -f "$destination" ]] || cp -- "$current" "$destination"
  rm -f "$current"
done
python3 "$dots_repo/tmux-agent-signals/install-windows-codex.py" "$codex_config"
printf 'Installed %d common skills, Windows-native guidance, and Codex tmux hooks under %s\n' \
  "${#common_skills[@]}" "$windows_home_linux"
