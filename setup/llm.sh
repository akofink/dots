#!/usr/bin/env bash

if [[ -n "${LLM_SETUP_COMPLETE:-}" ]]; then
  return
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)

if [[ -z "${UTIL_SETUP_COMPLETE:-}" ]]; then
  # shellcheck source=setup/util.sh
  source "$script_dir/util.sh"
fi

# install_llm_cli <name> <command> <url> <runner...>
#
# Installs an LLM CLI by downloading and running its installer script. Skips the
# install when <command> is already on PATH. Returns non-zero (without aborting
# the caller) when a prerequisite is missing or any step fails, so downstream
# config setup can still proceed.
install_llm_cli() {
  local name="$1"
  local command_name="$2"
  local url="$3"
  shift 3

  if command -v "$command_name" >/dev/null 2>&1; then
    echo "$name already installed; skipping."
    return 0
  fi

  if ! command -v curl >/dev/null 2>&1; then
    warn "curl not found; skipping $name install"
    return 1
  fi

  echo "Downloading $name installer script..."

  local install_script
  if ! install_script=$(mktemp); then
    warn "Failed to create temp file for $name installer; skipping"
    return 1
  fi

  if ! curl -fL --progress-bar "$url" -o "$install_script"; then
    rm -f "$install_script"
    warn "Failed to download $name installer; skipping"
    return 1
  fi

  echo "Running $name installer (inner downloads may be silent; watch htop)..."

  if ! "$@" "$install_script"; then
    rm -f "$install_script"
    warn "Failed to run $name installer; skipping"
    return 1
  fi

  rm -f "$install_script"
}

# shellcheck source=setup/npm-clis.sh
source "$script_dir/npm-clis.sh"

# Links the managed Pi launcher onto PATH. The official installer only does this
# when ~/.local/bin is on its PATH, which the isolated installer PATH below omits.
ensure_pi_link() {
  local launcher="$HOME/.pi/agent/bin/pi"
  local link="$HOME/.local/bin/pi"

  if [[ ! -x "$launcher" ]]; then
    warn "Pi managed launcher $launcher not found; cannot link pi onto PATH"
    return 1
  fi
  if [[ -L "$link" && "$(readlink "$link")" == "$launcher" ]]; then
    return 0
  fi
  if [[ -e "$link" ]]; then
    warn "Refusing to replace $link; pi may not be the managed install"
    return 1
  fi
  mkdir -p "$HOME/.local/bin" && ln -sfn "$launcher" "$link" || {
    warn "Failed to link $link to $launcher"
    return 1
  }
  echo "Linked $link -> $launcher"
}

install_pi_coding_agent() {
  local managed_marker="$HOME/.pi/agent/install/managed-install.json"
  local node_path npm_path install_script installer_bin

  if [[ -f "$managed_marker" && -x "$HOME/.pi/agent/bin/pi" ]]; then
    echo "Pi Coding Agent managed install already present; skipping."
    ensure_pi_link
    return
  fi

  if ! command -v curl >/dev/null 2>&1; then
    warn "curl not found; skipping Pi Coding Agent install"
    return 1
  fi
  node_path=$(command -v node) || {
    warn "Node.js not found; skipping Pi Coding Agent install"
    return 1
  }
  npm_path=$(command -v npm) || {
    warn "npm not found; skipping Pi Coding Agent install"
    return 1
  }

  install_script=$(mktemp) || {
    warn "Failed to create temp file for Pi Coding Agent installer; skipping"
    return 1
  }
  installer_bin=$(mktemp -d) || {
    rm -f "$install_script"
    warn "Failed to create temporary PATH for Pi Coding Agent installer; skipping"
    return 1
  }
  if ! curl -fsSL https://pi.dev/install.sh -o "$install_script"; then
    rm -rf "$installer_bin" "$install_script"
    warn "Failed to download Pi Coding Agent installer; skipping"
    return 1
  fi

  # Exclude other global Pi executables while invoking the official installer.
  # That installs the managed copy without deleting npm/NVM installs that a
  # running session may still have loaded.
  ln -s "$node_path" "$installer_bin/node"
  ln -s "$npm_path" "$installer_bin/npm"
  if ! PATH="$installer_bin:/usr/bin:/bin:/usr/sbin:/sbin" sh "$install_script"; then
    rm -rf "$installer_bin" "$install_script"
    warn "Failed to install Pi Coding Agent; skipping"
    return 1
  fi
  rm -rf "$installer_bin" "$install_script"
  ensure_pi_link
}

# install_pi_extension <name> <source>
#
# Installs a Pi extension package and keeps setup best-effort. Skips when the
# package is already registered in Pi's global package settings.
install_pi_extension() {
  local name="$1"
  local source="$2"

  if ! command -v pi >/dev/null 2>&1; then
    warn "pi not found; skipping $name install"
    return 1
  fi

  if pi list 2>/dev/null | grep -Fq -- "$source"; then
    echo "Pi extension $name already installed; skipping."
    return 0
  fi

  echo "Installing Pi extension: $name ..."

  if ! pi install "$source"; then
    warn "Failed to install $name; skipping"
    return 1
  fi
}

# install_agent_skill <name> <installed_dir> <skills-add-args...>
#
# Installs a global agent skill via `npx -y skills add`, or the Atlassian-internal
# `@atlassian/skills` CLI on work machines. Skips when <installed_dir> already
# exists (~/.agents/skills/<skill> by default, or the agent directory that an
# `--agent` install copies into), and warns (without aborting) when npx is
# missing or the install fails.
install_agent_skill() {
  local name="$1"
  local installed_dir="$2"
  shift 2

  if [[ -d "$installed_dir" ]]; then
    echo "Agent skill $name already installed; skipping."
    return 0
  fi

  if ! command -v npx >/dev/null 2>&1; then
    warn "npx not found; skipping $name agent skill install"
    return 1
  fi

  echo "Installing agent skill: $name ..."

  local skills_cli=skills
  if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
    skills_cli=@atlassian/skills
  fi

  if ! npx -y "$skills_cli" add --yes "$@" -g; then
    warn "Failed to install $name agent skill; skipping"
    return 1
  fi
}

# install_claude_plugin <plugin@marketplace> <marketplace-source>
#
# Installs a user-scoped Claude Code plugin, adding its marketplace first when
# absent. Skips when the plugin is already installed and warns (without
# aborting) when claude is missing or a step fails.
install_claude_plugin() {
  local plugin="$1"
  local marketplace_source="$2"
  local marketplace="${plugin#*@}"

  if ! command -v claude >/dev/null 2>&1; then
    warn "claude not found; skipping $plugin plugin install"
    return 1
  fi

  if claude plugin list --json 2>/dev/null | jq -e --arg id "$plugin" 'any(.[]; .id == $id)' >/dev/null; then
    echo "Claude plugin $plugin already installed; skipping."
    return 0
  fi

  echo "Installing Claude plugin: $plugin ..."

  if ! claude plugin marketplace list --json 2>/dev/null | jq -e --arg name "$marketplace" 'any(.[]; .name == $name)' >/dev/null \
    && ! claude plugin marketplace add "$marketplace_source"; then
    warn "Failed to add Claude marketplace $marketplace; skipping"
    return 1
  fi

  if ! claude plugin install "$plugin"; then
    warn "Failed to install Claude plugin $plugin; skipping"
    return 1
  fi
}

# Pi discovers these files without changing an existing profile's settings or
# extension list. Keep a user's own theme or extension with the same name.
link_pi_themes() {
  local file src dest
  for file in themes/solarized-{light,dark}.json extensions/solarized-herdr.js; do
    src="$DOTS_REPO/templates/dot_pi/agent/$file"
    dest="$HOME/.pi/agent/$file"
    if [[ -e "$dest" || -L "$dest" ]]; then
      [[ "$dest" -ef "$src" ]] || warn "Keeping existing Pi resource: $dest"
    else
      install_symlink "$src" "$dest"
    fi
  done
}

# Clean up before any CLI can be launched, including on a links-only sync
# and on machines without private guidance. Verification must stay read-only.
if [[ "${LLM_VERIFY_ONLY:-0}" != 1 ]]; then
  migrated_codex=$(python3 -B "$DOTS_REPO/bin/retire-llm-routes.py") ||
    fatal "Failed to retire obsolete LLM settings"
  link_pi_themes
fi

# Tool installs are best-effort: each helper skips work that is already present
# and warns instead of aborting on failure. The `|| true` guards keep a single
# failed install from tripping `set -e` and skipping the config setup below.
# Synchronization uses LLM_LINK_ONLY to reapply links without rerunning installers.
if [[ "${LLM_LINK_ONLY:-0}" != 1 && "${LLM_VERIFY_ONLY:-0}" != 1 ]]; then
  echo "→ Installing Claude Code CLI..."
  install_llm_cli "Claude Code" claude "https://claude.ai/install.sh" bash || true

  echo "→ Installing Codex CLI..."
  install_llm_cli "Codex" codex "https://chatgpt.com/codex/install.sh" env CODEX_NON_INTERACTIVE=1 sh || true
  echo "→ Installing Pi Coding Agent..."
  install_pi_coding_agent || true
  # Seed before 'pi install' can create a packages-only settings file. Pi
  # resolves any declared but missing packages on startup.
  if [[ ! -e "$HOME/.pi/agent/settings.json" && ! -L "$HOME/.pi/agent/settings.json" ]]; then
    eval_template "$DOTS_REPO/templates/dot_pi/agent/settings.json" "$HOME/.pi/agent/settings.json" ''
  fi
  echo "→ Installing ACPX and Pi ACP adapter..."
  install_acpx || true
  install_ccusage || true
  install_chrome_devtools_axi || true
  echo "→ Installing Pi web search..."
  install_pi_extension "Pi web search" "npm:pi-web-search@1.6.0" || true
  echo "→ Installing Pi subagents..."
  install_pi_extension "Pi subagents" "npm:@gotgenes/pi-subagents@23.4.0" || true
  if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
    echo "→ Installing upstream unslop skill..."
    install_agent_skill "unslop" "$HOME/.agents/skills/unslop" mshumer/unslop --skill unslop --universal || true
  fi
  echo "→ Installing gh-axi skill..."
  install_agent_skill "gh-axi" "$HOME/.agents/skills/gh-axi" kunchenguid/gh-axi --skill gh-axi || true
  echo "→ Installing Lavish skill..."
  install_agent_skill "Lavish" "$HOME/.agents/skills/lavish" kunchenguid/lavish-axi --skill lavish || true
  # TypeSafe uses one install method per agent: the vendor plugin for Claude
  # and a Pi-only skills.sh copy, so neither agent loads a duplicate.
  echo "→ Installing TypeSafe skill..."
  install_claude_plugin typesafe@typesafe-ai typesafe-ai/skills || true
  install_agent_skill "TypeSafe" "$HOME/.pi/agent/skills/typesafe-ai" typesafe-ai/skills --skill typesafe-ai --agent pi || true

fi

board_links_status=0
if [[ "${LLM_LINK_ONLY:-0}" == 1 ]]; then
  if ! command -v envsubst >/dev/null 2>&1; then
    for envsubst_dir in /opt/homebrew/bin /opt/homebrew/opt/gettext/bin /usr/local/bin /usr/local/opt/gettext/bin /usr/bin; do
      if [[ -x "$envsubst_dir/envsubst" && ! -d "$envsubst_dir/envsubst" ]]; then
        PATH="$envsubst_dir:$PATH"
        export PATH
        break
      fi
    done
  fi
  if ! command -v envsubst >/dev/null 2>&1; then
    fatal "envsubst is required for agent links; install gettext before rerunning setup or sync."
  fi
  board_commands=(agent-board card-open take-turn)
  # Work machines leave quota-axi out: company policy, last checked 2026-12-30.
  [[ "${MACHINE_CLASS:-personal}" != personal ]] || board_commands+=(quota-axi)
  for board_command in "${board_commands[@]}"; do
    board_destination="$HOME/.local/bin/$board_command"
    if [[ -e "$board_destination" || -L "$board_destination" ]]; then
      if [[ ! -L "$board_destination" || "$(readlink "$board_destination")" != "$DOTS_REPO/bin/$board_command" ]]; then
        warn "Cannot link $board_command: $board_destination already exists; move it aside and rerun setup."
        board_links_status=1
        continue
      fi
    fi
    install_symlink "$DOTS_REPO/bin/$board_command" "$board_destination"
  done
fi

notes_repo="$NOTES_REPO"
# Keep private work-tool installation details in the canonical work skill.
work_tools_setup="$notes_repo/agents/skills/work-investigation-tools/scripts/setup.sh"
if [[ "${MACHINE_CLASS:-personal}" == work && "${LLM_LINK_ONLY:-0}" != 1 && "${LLM_VERIFY_ONLY:-0}" != 1 ]]; then
  if [[ -f "$work_tools_setup" ]]; then
    MACHINE_CLASS=work bash "$work_tools_setup" || warn "Work investigation tool setup incomplete; see its output."
  fi
fi
machine_class="${MACHINE_CLASS:-personal}"
agents_source="$notes_repo/agents/global-$machine_class.md"
agents_template="$HOME/.config/dots/agents/global-$machine_class.md"
has_notes_agents=1
if [[ ! -f "$agents_source" ]]; then
  has_notes_agents=0
  echo "Skipping notes-backed agent setup; missing $agents_source"
elif [[ "${LLM_VERIFY_ONLY:-0}" != 1 ]]; then
  python3 "$DOTS_REPO/bin/render-agent-guidance.py" --notes "$notes_repo" --class "$machine_class" ||
    fatal "Failed to render agent guidance; existing guidance was not replaced"
fi

link_skill_set() {
  local destination_root="$1"
  shift

  mkdir -p "$destination_root"
  for skill_name in "$@"; do
    local skill_source="$notes_repo/agents/skills/$skill_name"
    if [[ ! -d "$skill_source" ]]; then
      warn "Configured agent skill source is missing: $skill_source"
      return 1
    fi
    install_symlink "$skill_source" "$destination_root/$skill_name"
  done
}

unlink_skill_set() {
  local destination_root="$1"
  shift

  for skill_name in "$@"; do
    remove_symlink_if_points_to "$destination_root/$skill_name" "$notes_repo/agents/skills/$skill_name"
  done
}

unlink_retired_agent_skills() {
  local destination_root
  for destination_root in \
    "$HOME/.agents/skills" \
    "$HOME/.claude/skills" \
    "$HOME/.codex/skills" \
    "$HOME/.pi/agent/skills" \
    "$HOME/.rovodev/skills" \
    "$HOME/dev/.rovodev/skills"; do
    unlink_skill_set "$destination_root" managing-1password-cli agent-liaison
  done
  # The retired agent-liaison skill installed these helpers into ~/.local/bin.
  local retired_helper
  for retired_helper in liaison-relay liaison-replace; do
    remove_symlink_if_points_to "$HOME/.local/bin/$retired_helper" "$notes_repo/agents/skills/agent-liaison"
  done
}

# Remove the links left by the obsolete no-mistakes skill and its older link migrations. Only a link into
# the dots or notes checkout is dots' own; anything else of that name stays and is reported.
remove_obsolete_skill_set() {
  local destination_root="$1"
  local entry

  [[ -d "$destination_root" ]] || return 0
  for entry in "$destination_root"/no-mistakes "$destination_root"/no-mistakes.*; do
    [[ -e "$entry" || -L "$entry" ]] || continue
    remove_symlink_if_points_to "$entry" "$DOTS_REPO"
    remove_symlink_if_points_to "$entry" "$notes_repo"
    [[ ! -e "$entry" && ! -L "$entry" ]] || warn "Keeping $entry: not a link into dots or notes; remove it yourself if it is obsolete"
  done
}

remove_obsolete_agent_skills() {
  local destination_root
  for destination_root in \
    "$HOME/.agents/skills" \
    "$HOME/.claude/skills" \
    "$HOME/.codex/skills" \
    "$HOME/.pi/skills" \
    "$HOME/.pi/agent/skills" \
    "$HOME/.rovodev/skills" \
    "$HOME/dev/.rovodev/skills"; do
    remove_obsolete_skill_set "$destination_root"
  done
}

# link_pi_extensions symlinks canonical pi extensions from the notes repo into
# ~/.pi/agent/extensions where pi auto-discovers them. unlink_pi_extensions
# reverses that when the notes repo is unavailable.
link_pi_agents() {
  local source="$notes_repo/agents/pi-agents"
  [[ -d "$source" ]] || return 0
  mkdir -p "$HOME/.pi/agent/agents"
  local agent_file
  for agent_file in "$source"/*.md; do
    [[ -f "$agent_file" ]] || continue
    install_symlink "$agent_file" "$HOME/.pi/agent/agents/$(basename -- "$agent_file")"
  done
}

unlink_pi_agents() {
  local source="$notes_repo/agents/pi-agents"
  local agent_file
  for agent_file in "$source"/*.md; do
    [[ -f "$agent_file" ]] || continue
    remove_symlink_if_points_to "$HOME/.pi/agent/agents/$(basename -- "$agent_file")" "$agent_file"
  done
}

seed_pi_subagent_settings() {
  # Seed only: preserve operator/project configuration on subsequent setup runs.
  if [[ ! -e "$HOME/.pi/agent/subagents.json" && ! -L "$HOME/.pi/agent/subagents.json" ]]; then
    eval_template "$DOTS_REPO/templates/dot_pi/agent/subagents.json" "$HOME/.pi/agent/subagents.json" ''
  fi
}

seed_agent_workflow_defaults() {
  # Versioned, seed-only activation. Never overwrite an operator's disable switch.
  local config="${XDG_CONFIG_HOME:-$HOME/.config}/agent-workflow/defaults.json"
  if [[ ! -e "$config" && ! -L "$config" ]]; then
    (umask 077; mkdir -p "$(dirname -- "$config")"; set -o noclobber
      printf '%s\n' '{"schema":1,"enabled":true}' > "$config")
  fi
  # The inbox adapter refuses its state directory unless it is 700. On a new host, a hook or a dispatch
  # that makes a folder below it first would create it with the login umask.
  local state="${XDG_STATE_HOME:-$HOME/.local/state}/agent-workflow"
  if [[ ! -L "$state" ]]; then
    (umask 077; mkdir -p "$state")
    chmod 700 "$state"
  fi
}

seed_model_route_overrides() {
  # The notes model router reads this file for this machine's paused providers and pins, and an
  # operator edits it by hand, so it is created only when absent and never rewritten. A dangling
  # symlink counts as present. The path must match the router's local.json lookup.
  local config="${XDG_CONFIG_HOME:-$HOME/.config}/model-route/local.json"
  if [[ ! -e "$config" && ! -L "$config" ]]; then
    (umask 077; mkdir -p "$(dirname -- "$config")"; set -o noclobber
      printf '%s\n' '{"paused_providers": [], "pins": []}' > "$config")
  fi
}

# The notes copy of pi-event-monitor is the only one. Pi fails to start when the
# upstream package also loads, since both register the same tools, so drop that
# package's entry once the copy is linked. Everything else in settings stays.
retire_pi_event_monitor_package() {
  local settings="$HOME/.pi/agent/settings.json" updated
  local is_monitor='((if type == "object" then .source else . end) | test("github\\.com[/:]Helmi/pi-event-monitor(\\.git)?(@.*)?$"))'

  [[ -e "$HOME/.pi/agent/extensions/pi-event-monitor.ts" && -f "$settings" ]] || return 0
  jq -e "any(.packages[]?; $is_monitor)" "$settings" >/dev/null 2>&1 || return 0
  updated=$(jq "del(.packages[] | select($is_monitor))" "$settings") || {
    warn "Failed to remove the pi-event-monitor package from $settings"
    return 0
  }
  printf '%s\n' "$updated" >"$settings"
  echo "Removed the pi-event-monitor package from Pi settings; the notes copy replaces it."
}

link_pi_extensions() {
  link_pi_agents
  seed_pi_subagent_settings
  seed_agent_workflow_defaults
  seed_model_route_overrides
  local pi_extensions_source="$notes_repo/agents/pi-extensions"

  [[ -d "$pi_extensions_source" ]] || return 0
  mkdir -p "$HOME/.pi/agent/extensions"
  local extension_file
  for extension_file in "$pi_extensions_source"/*.ts; do
    [[ -f "$extension_file" ]] || continue
    install_symlink "$extension_file" "$HOME/.pi/agent/extensions/$(basename -- "$extension_file")"
  done
  retire_pi_event_monitor_package
}

unlink_pi_extensions() {
  unlink_pi_agents
  local pi_extensions_source="$notes_repo/agents/pi-extensions"

  [[ -d "$pi_extensions_source" ]] || return 0
  local extension_file
  for extension_file in "$pi_extensions_source"/*.ts; do
    remove_symlink_if_points_to "$HOME/.pi/agent/extensions/$(basename -- "$extension_file")" "$extension_file"
  done
}

# TWG owns its canonical global install under ~/.agents/skills. Link only its
# named skills into the additional work-machine LLM paths; sourcing Rovo's bundled
# snapshot can leave those consumers on stale binary metadata after a CLI update.
# Rovo/RovoDev discover their own skills and are intentionally not linked here.
twg_skills_source="$HOME/.agents/skills"
twg_legacy_skills_source="$HOME/.local/share/rovo/current/twg/skills"

# discover_twg_skills selects only TWG-named directories from the canonical
# install root, which also contains unrelated agent skills.
twg_skills=()
discover_twg_skills() {
  twg_skills=()
  [[ -d "$twg_skills_source" ]] || return 0
  local entry skill_name
  for entry in "$twg_skills_source"/*/; do
    [[ -d "$entry" ]] || continue
    skill_name=$(basename -- "${entry%/}")
    [[ "$skill_name" == twg || "$skill_name" == twg-* ]] || continue
    twg_skills+=("$skill_name")
  done
}

link_twg_skill_set() {
  local destination_root="$1"

  [[ -d "$twg_skills_source" ]] || return 0
  mkdir -p "$destination_root"
  unlink_twg_skill_set "$destination_root"
  local skill_name
  for skill_name in "${twg_skills[@]}"; do
    local skill_source="$twg_skills_source/$skill_name"
    if [[ -d "$skill_source" ]]; then
      install_symlink "$skill_source" "$destination_root/$skill_name"
    fi
  done
}

# unlink_twg_skill_set removes only TWG-named links that point into the current
# canonical source or the retired Rovo snapshot. It scans the destination rather
# than the discovered set to clean renamed/removed skills and migration leftovers.
unlink_twg_skill_set() {
  local destination_root="$1"

  [[ -d "$destination_root" ]] || return 0
  local entry skill_name
  for entry in "$destination_root"/*; do
    [[ -L "$entry" ]] || continue
    skill_name=$(basename -- "$entry")
    [[ "$skill_name" == twg || "$skill_name" == twg-* ]] || continue
    remove_symlink_if_points_to "$entry" "$twg_skills_source"
    remove_symlink_if_points_to "$entry" "$twg_legacy_skills_source"
  done
}

unlink_notes_symlinks() {
  remove_symlink_if_points_to "$HOME/.agents/AGENTS.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/.claude/AGENTS.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/.claude/CLAUDE.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/.codex/AGENTS.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/.pi/AGENTS.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/.pi/agent/AGENTS.md" "$notes_repo"
  local instruction
  for instruction in "$HOME/.agents/AGENTS.md" "$HOME/.claude/CLAUDE.md" "$HOME/.codex/AGENTS.md" "$HOME/.pi/agent/AGENTS.md"; do
    remove_symlink_if_points_to "$instruction" "$HOME/.config/dots/agents"
  done
  remove_symlink_if_points_to "$HOME/dev/CLAUDE.md" "$HOME/dev/AGENTS.md"
  remove_symlink_if_points_to "$HOME/dev/AGENTS.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/dev/AGENTS.bbc-core.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/dev/AGENTS.dss.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/.rovodev/AGENTS.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/.rovo/AGENTS.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/.rovodev/AGENTS.md" "$HOME/.config/dots/agents"
  remove_symlink_if_points_to "$HOME/.rovo/AGENTS.md" "$HOME/.config/dots/agents"

  unlink_skill_set "$HOME/.agents/skills" "${common_skills[@]}" "${work_skills[@]}"
  unlink_skill_set "$HOME/.claude/skills" "${common_skills[@]}" "${work_skills[@]}"
  unlink_skill_set "$HOME/.codex/skills" "${common_skills[@]}" "${work_skills[@]}"
  unlink_skill_set "$HOME/.pi/agent/skills" "${common_skills[@]}" "${work_skills[@]}"
  unlink_retired_agent_skills
  unlink_pi_extensions
  unlink_skill_set "$HOME/.rovodev/skills" "${common_skills[@]}" "${work_skills[@]}"
  unlink_skill_set "$HOME/dev/.rovodev/skills" "${common_skills[@]}" "${work_skills[@]}"
  unlink_skill_set "$HOME/.agents/skills" herdr
  unlink_skill_set "$HOME/.claude/skills" herdr
  unlink_skill_set "$HOME/.codex/skills" herdr
  unlink_skill_set "$HOME/.pi/agent/skills" herdr
  unlink_skill_set "$HOME/.rovodev/skills" herdr
  unlink_skill_set "$HOME/dev/.rovodev/skills" herdr
  remove_obsolete_agent_skills

  local twg_dest
  for twg_dest in "${twg_skill_dests[@]}"; do
    unlink_twg_skill_set "$twg_dest"
  done
}

common_skills=(agent-feedback-guidance akagent operator-cards agent-orchestrator coding-workflow delegating-work durable-work-notes pr-and-issue-rules pr-review quota-axi skills-via-dots-notes task-self-cleanup tmux)
work_skills=(atlas-updates bbc-conversion-cohort-ops confluence-work-blog creating-switcheroo-gates elbow-pits-oncall email-pr-review-triage frontend-engineer-roster jira-ticket-authoring preprod-asap-testing querying-bbc-core-reporting-db reading-non-hello-jira sfx-token-refresh slack-mcp work-agent-orchestrator work-coding-workflow work-identity work-investigation-tools work-pr-review)
# Older notes checkouts have no manifests; retain the historical lists until notes is updated.
runbook_selection=$(python3 "$DOTS_REPO/bin/runbook-skills.py" "$notes_repo/agents/skills" \
  "${MACHINE_CLASS:-personal}" "$HOME/.config/dots/runbooks.env") || fatal "Failed to select runbook skills"
manifest_mode=0
if [[ "$runbook_selection" == manifest$'\n'* || "$runbook_selection" == manifest ]]; then
  manifest_mode=1
  common_skills=()
  work_skills=()
  while IFS=' ' read -r state name; do
    case "$state" in
      on) common_skills+=("$name") ;;
      off) work_skills+=("$name") ;;
    esac
  done <<< "$runbook_selection"
fi

notes_skill_dests=(
  "$HOME/.agents/skills"
  "$HOME/.claude/skills"
  "$HOME/.codex/skills"
  "$HOME/.pi/agent/skills"
)
if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
  notes_skill_dests+=(
    "$HOME/.rovodev/skills"
    "$HOME/dev/.rovodev/skills"
  )
fi

verify_skill_set() {
  local destination_root="$1"
  shift
  local failed=0
  local skill_name
  local skill_source
  local destination
  local current_target

  for skill_name in "$@"; do
    skill_source="$notes_repo/agents/skills/$skill_name"
    destination="$destination_root/$skill_name"
    if [[ ! -d "$skill_source" ]]; then
      warn "Configured agent skill source is missing: $skill_source"
      failed=1
      continue
    fi
    if [[ ! -L "$destination" ]]; then
      warn "Configured agent skill link is missing: $destination"
      failed=1
      continue
    fi
    current_target=$(readlink -- "$destination") || {
      warn "Unable to read configured agent skill link: $destination"
      failed=1
      continue
    }
    if [[ "$current_target" != "$skill_source" ]]; then
      warn "Configured agent skill link points to $current_target, expected $skill_source"
      failed=1
      continue
    fi
    if [[ ! -f "$destination/SKILL.md" ]]; then
      warn "Configured agent skill link is broken or incomplete: $destination"
      failed=1
    fi
  done

  return "$failed"
}

is_selected_notes_skill() {
  local candidate="$1" selected
  for selected in "${common_skills[@]}"; do
    [[ "$candidate" != "$selected" ]] || return 0
  done
  return 1
}

verify_no_unselected_notes_skills() {
  local root="$1" entry name target failed=0
  for entry in "$root"/*; do
    [[ -L "$entry" ]] || continue
    name=${entry##*/}
    target=$(readlink -- "$entry") || return 1
    [[ "$target" == "$notes_repo/agents/skills/$name" && -f "$target/runbook.json" ]] || continue
    if ! is_selected_notes_skill "$name"; then
      warn "Unexpected notes skill link: $entry"
      failed=1
    fi
  done
  return "$failed"
}

remove_unselected_notes_skills() {
  local root="$1" entry name
  for entry in "$root"/*; do
    [[ -L "$entry" ]] || continue
    name=${entry##*/}
    [[ -f "$notes_repo/agents/skills/$name/runbook.json" ]] || continue
    if ! is_selected_notes_skill "$name"; then
      remove_symlink_if_points_to "$entry" "$notes_repo/agents/skills/$name"
    fi
  done
}

link_notes_skill_set() {
  local failed=0
  local destination_root
  remove_obsolete_agent_skills
  unlink_retired_agent_skills
  for destination_root in "${notes_skill_dests[@]}"; do
    if [[ "$manifest_mode" == 1 ]]; then
      remove_unselected_notes_skills "$destination_root"
    fi
    remove_symlink_if_points_to "$destination_root/working-state-cleanup" "$notes_repo/agents/skills/working-state-cleanup"
    link_skill_set "$destination_root" "${common_skills[@]}" || failed=1
    if [[ "$manifest_mode" == 0 && "${MACHINE_CLASS:-personal}" == "work" ]]; then
      link_skill_set "$destination_root" "${work_skills[@]}" || failed=1
    fi
  done
  local helper_src
  for helper_src in \
    "$notes_repo/agents/skills/agent-orchestrator/scripts/wake-orchestrator" \
    "$notes_repo/agents/skills/agent-orchestrator/scripts/agent-workflow"; do
    if [[ -f "$helper_src" ]]; then
      install_symlink "$helper_src" "$HOME/.local/bin/${helper_src##*/}" || failed=1
    fi
  done
  return "$failed"
}

link_development_guidance() {
  local dev_agents_template="$notes_repo/agents/guidance/dev-root-personal.md"
  if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
    dev_agents_template="$notes_repo/agents/guidance/dev-root-work.md"
  fi
  # No ~/dev/CLAUDE.md: an ancestor CLAUDE.md stops Claude Code loading every
  # repository AGENTS.md below ~/dev. Remove the pointer earlier setups made.
  remove_symlink_if_points_to "$HOME/dev/CLAUDE.md" "$HOME/dev/AGENTS.md"
  if [[ -f "$dev_agents_template" ]]; then
    install_symlink "$dev_agents_template" "$HOME/dev/AGENTS.md"
  fi

  if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
    if [[ -f "$notes_repo/agents/guidance/bitbucket-core.md" ]]; then
      install_symlink "$notes_repo/agents/guidance/bitbucket-core.md" "$HOME/dev/AGENTS.bbc-core.md"
    fi
    if [[ -f "$notes_repo/agents/guidance/dss.md" ]]; then
      install_symlink "$notes_repo/agents/guidance/dss.md" "$HOME/dev/AGENTS.dss.md"
    fi
  fi
}

verify_notes_skill_set() {
  local failed=0
  local destination_root
  for destination_root in "${notes_skill_dests[@]}"; do
    verify_skill_set "$destination_root" "${common_skills[@]}" || failed=1
    if [[ "$manifest_mode" == 0 && "${MACHINE_CLASS:-personal}" == "work" ]]; then
      verify_skill_set "$destination_root" "${work_skills[@]}" || failed=1
    elif [[ "$manifest_mode" == 1 ]]; then
      verify_no_unselected_notes_skills "$destination_root" || failed=1
    fi
  done
  return "$failed"
}

remove_managed_rovodev_config() {
  [[ -f "$HOME/.rovodev/config.yml" ]] || return 0

  local rendered_config
  rendered_config=$(mktemp) || return 0
  if envsubst '$NOTES_REPO' < "$DOTS_REPO/templates/dot_rovodev/config.yml" > "$rendered_config" \
    && cmp -s "$rendered_config" "$HOME/.rovodev/config.yml"; then
    rm -f "$HOME/.rovodev/config.yml"
  fi
  rm -f "$rendered_config"
}

sync_codex_work_rules() {
  local source="$DOTS_REPO/templates/dot_codex/rules/work.rules"
  local destination="$HOME/.codex/rules/work.rules"

  if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
    mkdir -p "$HOME/.codex/rules"
    eval_template "$source" "$destination" ''
  elif [[ -f "$destination" ]] && cmp -s "$source" "$destination"; then
    rm -f "$destination"
  fi
}

retire_codex_default_rules() {
  bash "$DOTS_REPO/bin/codex-retire-rules.sh" "$HOME/.codex/rules/default.rules" ||
    warn "Could not retire blanket Codex allow rules"
}

# Non-rovo LLM CLIs that should surface the rovo-managed twg skills on work
# machines. Rovo/RovoDev are omitted because they load the twg bundle natively.
twg_skill_dests=(
  "$HOME/.claude/skills"
  "$HOME/.codex/skills"
  "$HOME/.pi/agent/skills"
)
discover_twg_skills

# Managed work policy ignores user permission rules, so work access is widened
# through sandbox settings; other roles drop entries that still match.
sync_claude_work_settings() {
  local action=remove
  [[ "${MACHINE_CLASS:-personal}" == "work" ]] && action=apply
  python3 "$DOTS_REPO/bin/claude-work-settings.py" "$action" \
    "$DOTS_REPO/templates/dot_claude/work-settings.json" "$HOME/.claude/settings.json"
}

# Personal-machine Claude preferences and allow rules (additive: arrays are unioned, scalars set).
# Work hosts are governed by managed policy, so they get only the work fragment.
sync_claude_personal_settings() {
  local fragment="$DOTS_REPO/templates/dot_claude/personal-settings.json"
  local settings="$HOME/.claude/settings.json" tmp
  [[ "${MACHINE_CLASS:-personal}" == "work" ]] && return 0
  # The merge only appends, so a SessionStart entry that has since gained a matcher would stay
  # beside its new form. Drop entries that equal a fragment entry without its matcher.
  if [[ -f "$settings" ]]; then
    tmp=$(mktemp "${settings}.XXXXXX") || fatal "Failed to create Claude settings temp file"
    if jq --slurpfile fragment "$fragment" '
        [$fragment[0].hooks.SessionStart[] | select(has("matcher")) | del(.matcher)] as $old
        | if (.hooks | type) == "object" and (.hooks.SessionStart | type) == "array"
          then .hooks.SessionStart |= map(select(. as $entry | any($old[]; . == $entry) | not))
          else . end' "$settings" > "$tmp"; then
      chmod 600 "$tmp"
      mv -f "$tmp" "$settings"
    else
      rm -f "$tmp"
    fi
  fi
  python3 "$DOTS_REPO/bin/claude-work-settings.py" apply "$fragment" "$settings"
}

# Plain interface preferences, on every machine class. Work machines take nothing else from the
# personal fragment: hooks, permissions, connectors, plugins, model and effort are left to company
# policy (checked against the Claude Code settings docs 2026-12-30).
sync_claude_interface_settings() {
  python3 "$DOTS_REPO/bin/claude-work-settings.py" apply \
    "$DOTS_REPO/templates/dot_claude/interface-settings.json" "$HOME/.claude/settings.json"
}

# Personal-machine Codex hooks: the guidance-change notice. Appended, because Codex keys hook trust by
# position. Codex skips a new hook until the operator trusts it in /hooks; nothing here records trust.
sync_codex_personal_hooks() {
  # Also the pending-inbox notice. Its command execs all the way down, because its script takes its parent to be
  # Codex. Off with AGENT_INBOX_MCP=0 and in Codex cloud sessions.
  # Where a notice does not run (recorded 2027-01-01, Codex 0.180.0):
  # - Work hosts, in Claude Code and Codex: custom user hooks are known not to load (checked 2026-12-30), and
  #   neither CLI's notice hooks are installed there.
  # - Dispatched Codex children run with `--disable hooks`, so only operator-launched sessions get these.
  # - No repeated-call notice in Codex, not built (off switch elsewhere: REPEAT_CALL_NOTICE=0): it tells a
  #   parent, only dispatched children have one, and their hooks are off.
  local hooks="$HOME/.codex/hooks.json"
  [[ "${MACHINE_CLASS:-personal}" == "work" ]] && return 0
  [[ -d "$HOME/.codex" ]] || return 0
  if [[ -L "$hooks" || -L "$HOME/.codex" ]]; then
    warn "Leaving $hooks unchanged: it or its directory is a symlink"
    return 0
  fi
  python3 "$DOTS_REPO/bin/claude-work-settings.py" apply \
    "$DOTS_REPO/templates/dot_codex/personal-hooks.json" "$hooks"
}

set_claude_base_settings() {
  local claude_settings="$HOME/.claude/settings.json"
  local claude_settings_tmp
  local retired_rules
  # Converge away the allow rules for the retired liaison-relay helper. Rules
  # match command text, so each spelling was listed.
  retired_rules=$(jq -nc --arg home "$HOME" '["liaison-relay", "~/.local/bin/liaison-relay",
    "\($home)/.local/bin/liaison-relay", "~/.claude/skills/agent-liaison/scripts/liaison-relay",
    "\($home)/.claude/skills/agent-liaison/scripts/liaison-relay"] | map("Bash(\(.) *)")') ||
    fatal "Failed to build retired Claude rules"
  local base_filter='.autoMemoryEnabled = false | .permissions.defaultMode = "auto"
    | if (.permissions.allow | type) == "array" then .permissions.allow -= $retired else . end
    | if (.sandbox.excludedCommands? | type) == "array" then .sandbox.excludedCommands -= ["liaison-relay *", "~/.local/bin/liaison-relay *"] else . end'
  mkdir -p "$(dirname -- "$claude_settings")"
  claude_settings_tmp=$(mktemp "${claude_settings}.XXXXXX") || fatal "Failed to create Claude settings temp file"
  if [[ -f "$claude_settings" ]]; then
    jq --argjson retired "$retired_rules" "$base_filter" "$claude_settings" > "$claude_settings_tmp" || fatal "Failed to update Claude base settings"
  else
    jq -n --argjson retired "$retired_rules" "{} | $base_filter" > "$claude_settings_tmp" || fatal "Failed to create Claude base settings"
  fi
  chmod 600 "$claude_settings_tmp"
  mv -f "$claude_settings_tmp" "$claude_settings"
}

# Direct-CLI inbox for operator-launched Claude Code and Codex sessions (attended mode). It is on by
# default. The explicit host-local opt-out is a private ~/.config/agent-workflow/direct-cli.json with
# {"schema":1,"attended_default":false}; that file (or an unreadable, symlinked or unrecognized one)
# converges these entries away. An absent file means enabled. Pi loads its native inbox extension
# (link_pi_extensions) and needs no entry here; PI_AGENT_INBOX=0 opts a Pi process out.
# The switch is resolved from HOME, like the files it governs, never from XDG_CONFIG_HOME: a shell
# with an isolated XDG directory (a probe) that triggers a sync must not converge the entries away.
# Dispatched children stay unattended: dispatch-agent marks them AGENT_INBOX_MODE=unattended and
# overrides the same server name, so a child never runs a second, attended server.
agent_inbox_adapter() {
  printf '%s' "$notes_repo/agents/skills/agent-orchestrator/scripts/agent-inbox-mcp"
}

agent_inbox_attended_enabled() {
  local switch="$HOME/.config/agent-workflow/direct-cli.json"
  # Work hosts are hookless (direct-cli-inbox.md): disabled here, the sync functions converge any managed entries away.
  [[ "${MACHINE_CLASS:-personal}" != "work" ]] || return 1
  [[ -x "$(agent_inbox_adapter)" ]] || return 1
  [[ -e "$switch" || -L "$switch" ]] || return 0
  [[ -f "$switch" && ! -L "$switch" ]] || return 1
  jq -e '.schema == 1 and (.attended_default == null or .attended_default == true)' "$switch" > /dev/null 2>&1
}

# Resume hook (bin/claude-resume.py): tells hc how to start a Claude session again after its terminal is lost.
# A workaround until Claude Code reports that itself (herdrdev/herdr-core#510, anthropics/claude-code#112408).
# On by default wherever hc is; DOTS_CLAUDE_RESUME=0, in the environment or machine.env, removes it. A managed
# policy that allows no user hooks leaves it out too, and the script says so once. Work hosts are untested: custom
# inbox hooks are known not to load there (checked 2026-12-30).
sync_claude_resume_hook() {
  local machine_env="${DOTS_MACHINE_ENV_FILE:-$HOME/.config/dots/machine.env}" enabled action=remove
  if [[ -z "${DOTS_CLAUDE_RESUME+x}" && -r "$machine_env" ]]; then
    # shellcheck source=/dev/null
    enabled=$(source "$machine_env" > /dev/null || :; printf '%s' "${DOTS_CLAUDE_RESUME:-1}") || enabled=1
  else
    enabled=${DOTS_CLAUDE_RESUME:-1}
  fi
  [[ "$enabled" != 0 ]] && { command -v hc > /dev/null || [[ -x "$HOME/.local/bin/hc" ]]; } && action=install
  command -v python3 > /dev/null || return 0
  [[ -d "$HOME/.claude" ]] || return 0
  python3 "$DOTS_REPO/bin/claude-resume.py" "$action" || warn "Claude resume hook not ${action}ed"
}

# Turn-end operator card check (notes skills/operator-cards/card-check.py): a Claude turn that ends by asking
# the operator something, with no card for it, is told once to send one. DOTS_CARD_CHECK=0, in the
# environment or machine.env, removes it. Left off work hosts: custom user hooks are known not to load there
# (checked 2026-12-30). Codex and Pi have no entry yet.
sync_claude_card_check() {
  local script="$notes_repo/agents/skills/operator-cards/card-check.py" action=install
  local machine_env="${DOTS_MACHINE_ENV_FILE:-$HOME/.config/dots/machine.env}" enabled
  if [[ -z "${DOTS_CARD_CHECK+x}" && -r "$machine_env" ]]; then
    # shellcheck source=/dev/null
    enabled=$(source "$machine_env" > /dev/null || :; printf '%s' "${DOTS_CARD_CHECK:-1}") || enabled=1
  else
    enabled=${DOTS_CARD_CHECK:-1}
  fi
  [[ "$enabled" == 0 || "${MACHINE_CLASS:-personal}" == work ]] && action=remove
  command -v python3 > /dev/null || return 0
  [[ -d "$HOME/.claude" && -f "$script" ]] || return 0
  python3 "$script" "$action" || warn "Operator card check hook not ${action}ed"
}

# Claude user settings: exactly the adapter's four hook handlers and six scoped tool allows.
# The user-scope MCP server goes through Claude's own CLI, which owns ~/.claude.json.
sync_claude_agent_inbox() {
  local settings="$HOME/.claude/settings.json" generated='' enabled=false tmp want have
  if agent_inbox_attended_enabled; then
    generated=$("$(agent_inbox_adapter)" config --cli claude --mode auto) || fatal "Failed to generate agent-inbox Claude config"
    enabled=true
  fi
  if [[ -f "$settings" ]]; then
    tmp=$(mktemp "${settings}.XXXXXX") || fatal "Failed to create Claude settings temp file"
    jq --argjson on "$enabled" --argjson gen "${generated:-null}" '
      def ours: (.command // "") | test("/agent-inbox-mcp.? hook([ ;]|$)");
      .hooks = ((.hooks // {})
        | with_entries(.value |= (map(.hooks |= map(select(ours | not))) | map(select((.hooks | length) > 0))))
        | with_entries(select(.value | length > 0)))
      | .permissions.allow = ((.permissions.allow // []) | map(select(startswith("mcp__agent-inbox__") | not)))
      | if $on then
          .hooks = reduce ($gen.settings.hooks | to_entries[]) as $e (.hooks; .[$e.key] = ((.[$e.key] // []) + $e.value))
          | .permissions.allow += $gen.settings.permissions.allow
        else . end
      | if (.hooks | length) == 0 then del(.hooks) else . end' "$settings" > "$tmp" || fatal "Failed to update Claude agent-inbox settings"
    if cmp -s "$tmp" "$settings"; then
      rm -f "$tmp"
    else
      chmod 600 "$tmp"
      mv -f "$tmp" "$settings"
    fi
  fi
  command -v claude > /dev/null || return 0
  have=$(jq -c '.mcpServers["agent-inbox"] // empty' "$HOME/.claude.json" 2> /dev/null || :)
  if [[ "$enabled" == true ]]; then
    want=$(jq -c '.mcp_config.mcpServers["agent-inbox"]' <<< "$generated")
    [[ "$have" == "$want" ]] && return 0
    [[ -n "$have" ]] && { claude mcp remove --scope user agent-inbox > /dev/null || fatal "Failed to replace agent-inbox MCP server"; }
    claude mcp add-json --scope user agent-inbox "$want" > /dev/null || fatal "Failed to add agent-inbox MCP server"
  elif [[ -n "$have" ]]; then
    claude mcp remove --scope user agent-inbox > /dev/null || fatal "Failed to remove agent-inbox MCP server"
  fi
}

# Work hosts register the Pi template's MCP servers for Claude Code at user scope, generated from
# the same template so the two cannot drift. Remote servers become type http and command servers
# become type stdio. Headers, args and env keep their ${VAR} references (Claude Code expands them at
# connect time); no credential value is written to ~/.claude.json. On other hosts only an entry
# identical to the generated one is removed. Do not shadow Claude's authenticated claude.ai
# Atlassian connector with a user-scope entry at the same URL (see README.md).
claude_pi_mcp_server_config() {
  jq -ce --arg n "$1" '.mcpServers[$n] | if has("url") then {type: "http", url, headers}
    else {type: "stdio", command, args} + (if .env then {env} else {} end) end' "$DOTS_REPO/templates/dot_pi/agent/mcp.json"
}

sync_claude_pi_mcp_server() {
  local name=$1 want have
  command -v claude > /dev/null || return 0
  want=$(claude_pi_mcp_server_config "$name") || fatal "Failed to generate $name Claude config"
  have=$(jq -c --arg n "$name" '.mcpServers[$n] // empty' "$HOME/.claude.json" 2> /dev/null || :)
  if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
    [[ "$have" == "$want" ]] && return 0
    [[ -n "$have" ]] && { claude mcp remove --scope user "$name" > /dev/null || fatal "Failed to replace $name MCP server"; }
    claude mcp add-json --scope user "$name" "$want" > /dev/null || fatal "Failed to add $name MCP server"
  elif [[ -n "$have" && "$have" == "$want" ]]; then
    claude mcp remove --scope user "$name" > /dev/null || fatal "Failed to remove $name MCP server"
  fi
}

sync_claude_pi_mcp_servers() {
  local name
  for name in integrations-service ops-sherpa code-navigator-mcp; do
    sync_claude_pi_mcp_server "$name"
  done
}

# Agents in ~/dev and the clones in ~/dev/repos start without a folder trust question, so those folders'
# hooks and project config run unasked. Personal machines only: work machines keep asking, because
# relaxing that prompt there is a corporate policy call (checked 2026-12-30). Codex: render_codex_config.
sync_dev_folder_trust() {
  [[ "${MACHINE_CLASS:-personal}" == personal ]] || return 0
  python3 "$DOTS_REPO/bin/folder-trust.py" apply || warn "Claude Code and Pi dev folder trust not recorded"
}

# The file or its directory is a symlink, so it may belong to another host.
codex_config_symlinked() {
  [[ -L "$1" || -L "${1%/*}" ]]
}

# Replace a Codex config with a prepared file, atomically, unless it changed since the snapshot
# was read (Codex may record or revoke trust at any time).
install_codex_config() {
  local staged="$1" snapshot="$2" config="$3" next
  next=$(mktemp "${config}.XXXXXX") || fatal "Failed to create Codex config temp file"
  cat "$staged" > "$next" || fatal "Failed to stage $config"
  chmod 600 "$next"
  if codex_config_symlinked "$config" || ! cmp -s "$snapshot" "$config"; then
    rm -f "$next"
    warn "Leaving $config unchanged: it changed during the update"
    return 0
  fi
  mv -f "$next" "$config" || fatal "Failed to replace $config"
}

# Create a missing Codex config, never over one that appears meanwhile (ln does not clobber).
create_codex_config() {
  local staged="$1" config="$2" next
  next=$(mktemp "${config}.XXXXXX") || fatal "Failed to create Codex config temp file"
  cat "$staged" > "$next" || fatal "Failed to stage $config"
  if codex_config_symlinked "$config" || ! ln "$next" "$config" 2> /dev/null; then
    warn "Leaving $config unchanged: it appeared during the update"
  fi
  rm -f "$next"
}

# Copy (never move) the snapshot into the backups, unless an independent file there already holds
# the same bytes. Never overwrites: a taken name moves to the next stamp, which stays in the
# 12-digit form dots-backups.sh recognizes.
backup_codex_config() {
  local snapshot="$1" config="$2" backup prefix stamp partial
  prefix=$(backup_path_prefix "$config") || fatal "Failed to determine backup path for $config"
  # Compare the snapshot, not the live file, which may have changed since it was read.
  for backup in "$prefix".old.*; do
    [[ -f "$backup" && ! -L "$backup" ]] && cmp -s "$snapshot" "$backup" && return 0
  done
  mkdir -p "$(dirname -- "$prefix")"
  stamp=$(date +%y%m%d%H%M%S) || fatal "Failed to generate backup timestamp"
  backup="$prefix.old.$stamp"
  # Complete a private copy first; ln then publishes it only where nothing exists.
  partial=$(mktemp "${prefix}.partial.XXXXXX") || fatal "Failed to back up $config"
  if ! cat "$snapshot" > "$partial"; then
    rm -f "$partial"
    fatal "Failed to back up $config"
  fi
  # A directory in the way would make ln create inside it, so skip any existing name first.
  until [[ ! -e "$backup" && ! -L "$backup" ]] && ln "$partial" "$backup" 2> /dev/null; do
    if [[ ! -e "$backup" && ! -L "$backup" ]]; then
      rm -f "$partial"
      fatal "Failed to back up $config"
    fi
    stamp=$((10#$stamp + 1))
    backup="$prefix.old.$stamp"
  done
  rm -f "$partial"
}

# Render config.toml over the existing file, keeping only Codex's hooks.state (the operator's hook
# trust). If the file is unparseable (it is then also backed up), its trust cannot be carried, it or
# its directory is a symlink, or python3 cannot validate TOML (no tomllib), it is left alone, and a
# missing one is not created.
render_codex_config() {
  local config="$HOME/.codex/config.toml" staged snapshot status=0
  if codex_config_symlinked "$config"; then
    warn "Leaving $config unchanged: it or its directory is a symlink"
    return 0
  fi
  staged=$(mktemp) || fatal "Failed to create Codex config temp file"
  snapshot=$(mktemp) || fatal "Failed to create Codex config temp file"
  envsubst < "$DOTS_REPO/templates/dot_codex/config.toml" > "$staged" || fatal "Failed to render Codex config"
  if [[ "${MACHINE_CLASS:-personal}" == work ]]; then
    # Use the same native HTTP endpoint as Pi. Do not start an OAuth flow during setup.
    jq -er '.mcpServers["atlassian-remote"].url | strings | "\n[mcp_servers.atlassian-remote]\nurl = \(@json)"' \
      "$DOTS_REPO/templates/dot_pi/agent/mcp.json" >> "$staged" || fatal "Failed to render Codex Atlassian MCP config"
  fi
  # Project trust is part of the render: it keeps only hooks.state from the live file.
  if [[ "${MACHINE_CLASS:-personal}" == personal ]]; then
    python3 "$DOTS_REPO/bin/folder-trust.py" codex "$staged" || warn "Codex dev folder trust not added"
  fi
  if [[ ! -e "$config" ]]; then
    # Nothing to preserve; still never install unvalidated TOML or a trust entry.
    python3 "$DOTS_REPO/bin/codex-hooks-state.py" --check /dev/null "$staged" || status=$?
    if [[ "$status" == 0 ]]; then
      create_codex_config "$staged" "$config"
    else
      warn "Not creating $config: the rendered template could not be validated"
    fi
  else
    python3 "$DOTS_REPO/bin/codex-hooks-state.py" --read "$config" > "$snapshot" || fatal "Failed to read $config"
    python3 "$DOTS_REPO/bin/codex-hooks-state.py" "$snapshot" "$staged" || status=$?
    if [[ "$status" != 0 ]]; then
      # Fail safe: the live file stays. An unparseable one also gets a backup before it is fixed.
      [[ "$status" != 2 ]] || backup_codex_config "$snapshot" "$config"
      warn "Leaving $config unchanged"
    elif ! cmp -s "$staged" "$snapshot"; then
      backup_codex_config "$snapshot" "$config"
      install_codex_config "$staged" "$snapshot" "$config"
    fi
  fi
  rm -f "$staged" "$snapshot"
}

# Codex config.toml: one marker-delimited block, rendered from the adapter's own per-launch entries.
sync_codex_agent_inbox() {
  local config="$HOME/.codex/config.toml" begin='# BEGIN agent-inbox (dots; host switch agent-workflow/direct-cli.json)'
  local end='# END agent-inbox' block='' tmp snapshot
  if codex_config_symlinked "$config"; then
    warn "Leaving $config unchanged: it or its directory is a symlink"
    return 0
  fi
  [[ -f "$config" ]] || return 0
  if agent_inbox_attended_enabled; then
    block=$("$(agent_inbox_adapter)" config --cli codex --mode auto |
      jq -r '"[mcp_servers.agent-inbox]", (.codex_config[] | sub("^mcp_servers\\.agent-inbox\\."; "") | sub("="; " = "))') ||
      fatal "Failed to generate agent-inbox Codex config"
  fi
  tmp=$(mktemp "${config}.XXXXXX") || fatal "Failed to create Codex config temp file"
  snapshot=$(mktemp) || fatal "Failed to create Codex config temp file"
  python3 "$DOTS_REPO/bin/codex-hooks-state.py" --read "$config" > "$snapshot" || fatal "Failed to read $config"
  if ! LC_ALL=C awk -v b="$begin" -v e="$end" '$0 == b { skip = 1; next } $0 == e { skip = 0; next } !skip' "$snapshot" > "$tmp"; then
    rm -f "$tmp" "$snapshot"
    warn "Leaving $config unchanged: filtering it failed"
    return 0
  fi
  # Codex writes new tables before a trailing comment, so its hooks.state can sit inside the block.
  if ! python3 "$DOTS_REPO/bin/codex-hooks-state.py" "$snapshot" "$tmp"; then
    rm -f "$tmp" "$snapshot"
    warn "Leaving $config unchanged"
    return 0
  fi
  if [[ -n "$block" ]]; then
    if LC_ALL=C grep -q '^\[mcp_servers\.agent-inbox\]' "$tmp"; then
      rm -f "$tmp" "$snapshot"
      printf 'Skipping agent-inbox Codex block: an unmanaged [mcp_servers.agent-inbox] exists in %s\n' "$config" >&2
      return 0
    fi
    if ! printf '%s\n%s\n%s\n' "$begin" "$block" "$end" >> "$tmp"; then
      rm -f "$tmp" "$snapshot"
      warn "Leaving $config unchanged: writing the new block failed"
      return 0
    fi
  fi
  if ! python3 "$DOTS_REPO/bin/codex-hooks-state.py" --check "$snapshot" "$tmp"; then
    warn "Leaving $config unchanged"
  elif ! cmp -s "$tmp" "$snapshot"; then
    install_codex_config "$tmp" "$snapshot" "$config"
  fi
  rm -f "$tmp" "$snapshot"
}

# The test-writer subagent is retired. Drop the link earlier setups made on every role, also once its
# notes target is gone. A real file, a link elsewhere and the folder itself stay.
if [[ "${LLM_VERIFY_ONLY:-0}" != 1 ]]; then
  remove_symlink_if_points_to "$HOME/.claude/agents/test-writer.md" "$notes_repo"
fi

if [[ "${LLM_VERIFY_ONLY:-0}" == 1 || "${LLM_LINK_ONLY:-0}" == 1 ]]; then
  status=$board_links_status
  if [[ "$has_notes_agents" -eq 1 ]]; then
    if [[ "${LLM_VERIFY_ONLY:-0}" != 1 ]]; then
      if [[ "${MACHINE_CLASS:-personal}" != "work" ]]; then
        # A role change must converge through the same cleanup path as a full
        # setup, or syncdots can leave work-only links on a personal machine.
        unlink_notes_symlinks
        remove_managed_rovodev_config
      fi

      install_symlink "$agents_template" "$HOME/.agents/AGENTS.md"
      install_symlink "$agents_template" "$HOME/.claude/CLAUDE.md"
      install_symlink "$agents_template" "$HOME/.codex/AGENTS.md"
      install_symlink "$agents_template" "$HOME/.pi/agent/AGENTS.md"
      sync_codex_work_rules
      retire_codex_default_rules
      link_notes_skill_set || status=$?
      link_pi_extensions
      link_development_guidance
      set_claude_base_settings
      sync_claude_interface_settings
      sync_claude_work_settings
      sync_claude_personal_settings
      sync_codex_personal_hooks
      sync_claude_agent_inbox
      sync_claude_resume_hook
      sync_claude_card_check
      sync_codex_agent_inbox

      if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
        install_symlink "$agents_template" "$HOME/.rovodev/AGENTS.md"
        install_symlink "$agents_template" "$HOME/.rovo/AGENTS.md"
        if [[ -d "$twg_skills_source" ]]; then
          for twg_dest in "${twg_skill_dests[@]}"; do
            link_twg_skill_set "$twg_dest"
          done
        else
          for twg_dest in "${twg_skill_dests[@]}"; do
            unlink_twg_skill_set "$twg_dest"
          done
        fi
      fi
    fi
    verify_notes_skill_set || status=$?
  else
    if [[ "${LLM_VERIFY_ONLY:-0}" != 1 ]]; then
      unlink_notes_symlinks
    fi
    echo "Skipping notes-backed agent skill verification; missing $agents_source"
  fi
  export LLM_SETUP_COMPLETE=1
  if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    exit "$status"
  fi
  if [[ "$status" -ne 0 || "${LLM_VERIFY_ONLY:-0}" == 1 ]]; then
    return "$status"
  fi
fi

# Legacy pi locations predate ~/.pi/agent; clean every notes-backed link so
# removed skills and prior notes layouts do not leave broken links behind.
unlink_legacy_pi_skills() {
  local legacy_skills_root="$HOME/.pi/skills"
  local entry

  [[ -d "$legacy_skills_root" ]] || return 0
  for entry in "$legacy_skills_root"/*; do
    [[ -L "$entry" ]] || continue
    remove_symlink_if_points_to "$entry" "$notes_repo"
  done
}

remove_symlink_if_points_to "$HOME/.pi/AGENTS.md" "$notes_repo"
unlink_legacy_pi_skills

mkdir -p \
  "$HOME/.agents" \
  "$HOME/.claude" \
  "$HOME/.codex" \
  "$HOME/.codex/rules" \
  "$HOME/.pi" \
  "$HOME/.pi/agent"

sync_codex_work_rules
retire_codex_default_rules

# Do not discard recovered local settings on this or a later warmup.
if [[ "$migrated_codex" != preserve ]]; then
  render_codex_config
fi
sync_codex_agent_inbox
eval_template "$DOTS_REPO/templates/dot_codex/rules/dots.rules" "$HOME/.codex/rules/dots.rules" ''
mkdir -p "$HOME/.pi/agent/extensions"
seed_pi_subagent_settings
eval_template \
  "$DOTS_REPO/templates/dot_pi/agent/extensions/hide-cost-footer.ts" \
  "$HOME/.pi/agent/extensions/hide-cost-footer.ts" \
  ''

pi_mcp_config_template="$DOTS_REPO/templates/dot_pi/agent/mcp.json"
if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
  eval_template "$pi_mcp_config_template" "$HOME/.pi/agent/mcp.json" ''
elif [[ -f "$HOME/.pi/agent/mcp.json" ]] && cmp -s "$pi_mcp_config_template" "$HOME/.pi/agent/mcp.json"; then
  rm -f "$HOME/.pi/agent/mcp.json"
fi

# Claude uses CLAUDE.md as its single global instruction path.
remove_symlink_if_points_to "$HOME/.claude/AGENTS.md" "$notes_repo"

set_claude_base_settings
sync_claude_interface_settings
sync_claude_work_settings
sync_claude_personal_settings
sync_codex_personal_hooks
sync_claude_agent_inbox
sync_claude_resume_hook
sync_claude_card_check
sync_claude_pi_mcp_servers
sync_dev_folder_trust

if [[ $has_notes_agents -eq 1 ]]; then
  install_symlink "$agents_template" "$HOME/.agents/AGENTS.md"
  install_symlink "$agents_template" "$HOME/.claude/CLAUDE.md"
  install_symlink "$agents_template" "$HOME/.codex/AGENTS.md"
  install_symlink "$agents_template" "$HOME/.pi/agent/AGENTS.md"

  link_notes_skill_set
  link_pi_extensions

  link_development_guidance
fi

if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
  mkdir -p "$HOME/.rovodev" "$HOME/.rovo"
  eval_template "$DOTS_REPO/templates/dot_rovodev/config.yml" "$HOME/.rovodev/config.yml" '$NOTES_REPO'

  if [[ $has_notes_agents -eq 1 ]]; then
    install_symlink "$agents_template" "$HOME/.rovodev/AGENTS.md"
    # Rovo CLI reads global memory from ~/.rovo/; config and MCP are tool-managed.
    install_symlink "$agents_template" "$HOME/.rovo/AGENTS.md"

    link_notes_skill_set
  else
    unlink_notes_symlinks
  fi

  # TWG's canonical install owns these skills independently of notes. Link its
  # current copies even when the notes repo is unavailable; unlink stale copies
  # from other agent roots if TWG is not installed.
  if [[ -d "$twg_skills_source" ]]; then
    for twg_dest in "${twg_skill_dests[@]}"; do
      link_twg_skill_set "$twg_dest"
    done
  else
    for twg_dest in "${twg_skill_dests[@]}"; do
      unlink_twg_skill_set "$twg_dest"
    done
  fi
else
  unlink_skill_set "$HOME/.agents/skills" "${work_skills[@]}"
  unlink_skill_set "$HOME/.claude/skills" "${work_skills[@]}"
  unlink_skill_set "$HOME/.codex/skills" "${work_skills[@]}"
  unlink_skill_set "$HOME/.pi/agent/skills" "${work_skills[@]}"
  unlink_skill_set "$HOME/.rovodev/skills" "${common_skills[@]}" "${work_skills[@]}"
  unlink_skill_set "$HOME/dev/.rovodev/skills" "${common_skills[@]}" "${work_skills[@]}"

  # twg skills are work-only; clear them on personal machines.
  for twg_dest in "${twg_skill_dests[@]}"; do
    unlink_twg_skill_set "$twg_dest"
  done

  remove_symlink_if_points_to "$HOME/dev/AGENTS.bbc-core.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/dev/AGENTS.dss.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/.rovodev/AGENTS.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/.rovo/AGENTS.md" "$notes_repo"
  remove_symlink_if_points_to "$HOME/.rovodev/AGENTS.md" "$HOME/.config/dots/agents"
  remove_symlink_if_points_to "$HOME/.rovo/AGENTS.md" "$HOME/.config/dots/agents"
  if [[ $has_notes_agents -eq 0 ]]; then
    unlink_notes_symlinks
  fi
  remove_managed_rovodev_config
fi

if [[ "$has_notes_agents" -eq 1 ]]; then
  verify_notes_skill_set
fi

export LLM_SETUP_COMPLETE=1
