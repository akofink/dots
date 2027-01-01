#!/usr/bin/env bash

# Cap the CPU of agent work at 80% of the machine: a systemd user slice, agents.slice, with
# CPUQuota = 80% x online cores and a lower CPUWeight than everything else, on every Linux host with a
# systemd user session. Whatever starts an agent puts it in the slice; templates/.zshrc does that for
# `claude` and `codex` typed by hand. DOTS_AGENT_CPU_CAP=0, usually in ~/.config/dots/machine.env,
# installs nothing. Never prompts or needs root, and moves or restarts nothing that is running. It
# removes nothing: see README.md to turn the cap off.
# Left out (checked 2027-01-01): macOS, which has no CPU cap on a process tree (measured that day),
# and Linux without a systemd user session.
if [[ -n "${AGENT_CAP_SETUP_COMPLETE:-}" ]]; then
  return
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=setup/home-guard.sh
source "$script_dir/home-guard.sh"
dots_home_guard "$(cd -- "$script_dir/.." && pwd)"

if [[ -z "${UTIL_SETUP_COMPLETE:-}" ]]; then
  # Needs no packages, so it skips env.sh's package step and its sudo prompt.
  # shellcheck source=setup/util.sh
  ENV_SETUP_COMPLETE=1 source "$script_dir/util.sh"
fi

agent_cap_opted_out() {
  local value="${DOTS_AGENT_CPU_CAP:-}"
  local machine_env="${DOTS_MACHINE_ENV_FILE:-$HOME/.config/dots/machine.env}"
  if [[ -z "${DOTS_AGENT_CPU_CAP+x}" && -r "$machine_env" ]]; then
    # shellcheck source=/dev/null
    value=$(source "$machine_env" >/dev/null && printf '%s' "${DOTS_AGENT_CPU_CAP:-}")
  fi
  case "$value" in
    0 | false | FALSE | no | NO | off | OFF) return 0 ;;
    *) return 1 ;;
  esac
}

# The service manager belongs to the account, not to HOME: a throwaway HOME must not reach it.
agent_cap_real_home() {
  local user real_home="${DOTS_SERVICE_HOME:-}"
  if [[ -z "$real_home" ]]; then
    user=$(id -un)
    [[ "$user" =~ ^[A-Za-z0-9._-]+$ ]] && eval "real_home=~$user"
  fi
  [[ -n "$real_home" && "$HOME" -ef "$real_home" ]]
}

agent_cap_setup() {
  agent_cap_opted_out && return 0
  agent_cap_real_home || return 0
  # macOS: nothing to install. No CPU cap on a process tree exists there (measured 2027-01-01).
  [[ "${DOTS_UNAME:-$(uname)}" == Linux ]] || return 0
  systemctl --user show-environment >/dev/null 2>&1 || return 0
  # A masked slice was turned off by hand.
  [[ "$(systemctl --user is-enabled agents.slice 2>/dev/null)" != masked ]] || return 0

  local cores unit="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/agents.slice"
  cores=$(getconf _NPROCESSORS_ONLN 2>/dev/null)
  if [[ ! "$cores" =~ ^[1-9][0-9]*$ ]] || ! command -v envsubst >/dev/null 2>&1; then
    warn "agent-cap needs envsubst and the online core count; not installed"
    return 0
  fi
  local -x AGENT_CPU_QUOTA=$((cores * 80))
  mkdir -p "$(dirname -- "$unit")" || return 1
  # shellcheck disable=SC2016 # envsubst's list of names
  eval_template "$DOTS_REPO/templates/systemd/agents.slice" "$unit" '$AGENT_CPU_QUOTA'
  systemctl --user daemon-reload || warn "agent-cap: daemon-reload failed"
}

agent_cap_setup || return 1
export AGENT_CAP_SETUP_COMPLETE=1
