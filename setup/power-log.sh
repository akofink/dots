#!/usr/bin/env bash

# Install the power and load log (bin/power-log.py) and its per-minute systemd user timer on a
# Linux host that opts in with DOTS_POWER_LOG=1, usually in ~/.config/dots/machine.env. Does nothing
# elsewhere. It removes nothing: see README.md to turn the timer off.
if [[ -n "${POWER_LOG_SETUP_COMPLETE:-}" ]]; then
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

power_log_opted_in() {
  local value="${DOTS_POWER_LOG:-}"
  local machine_env="${DOTS_MACHINE_ENV_FILE:-$HOME/.config/dots/machine.env}"
  if [[ -z "${DOTS_POWER_LOG+x}" && -r "$machine_env" ]]; then
    # shellcheck source=/dev/null
    value=$(source "$machine_env" >/dev/null && printf '%s' "${DOTS_POWER_LOG:-}")
  fi
  is_truthy "$value"
}

power_log_setup() {
  power_log_opted_in || return 0
  if [[ "$(uname)" != Linux ]] || ! systemctl --user show-environment >/dev/null 2>&1; then
    warn "power-log needs Linux with a systemd user session; not installed"
    return 0
  fi
  local unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user" unit
  install_symlink "$DOTS_REPO/bin/power-log.py" "$HOME/.local/bin/power-log"
  mkdir -p "$unit_dir"
  for unit in power-log.service power-log.timer; do
    cmp -s "$DOTS_REPO/templates/systemd/$unit" "$unit_dir/$unit" && continue
    if [[ -e "$unit_dir/$unit" || -L "$unit_dir/$unit" ]]; then
      backup_destination_if_needed "$unit_dir/$unit"
    fi
    cp -- "$DOTS_REPO/templates/systemd/$unit" "$unit_dir/$unit" || return 1
  done
  systemctl --user daemon-reload && systemctl --user enable --now power-log.timer
}

power_log_setup || return 1
export POWER_LOG_SETUP_COMPLETE=1
