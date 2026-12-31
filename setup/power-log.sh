#!/usr/bin/env bash

# Install the power and load log (bin/power-log.py) on every host where it finds a power source: a
# systemd user timer on Linux, a launchd agent on macOS, one sample a minute. DOTS_POWER_LOG=0, usually
# in ~/.config/dots/machine.env, leaves the host alone. Never prompts. It removes nothing: see
# README.md to turn the job off. Left out (checked 2026-12-31): hosts with no readable source, and
# Linux without a systemd user session.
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

power_log_opted_out() {
  local value="${DOTS_POWER_LOG:-}"
  local machine_env="${DOTS_MACHINE_ENV_FILE:-$HOME/.config/dots/machine.env}"
  if [[ -z "${DOTS_POWER_LOG+x}" && -r "$machine_env" ]]; then
    # shellcheck source=/dev/null
    value=$(source "$machine_env" >/dev/null && printf '%s' "${DOTS_POWER_LOG:-}")
  fi
  case "$value" in
    0 | false | FALSE | no | NO | off | OFF) return 0 ;;
    *) return 1 ;;
  esac
}

# The service managers belong to the account, not to HOME: a throwaway HOME must not reach them.
power_log_real_home() {
  local user real_home="${DOTS_SERVICE_HOME:-}"
  if [[ -z "$real_home" ]]; then
    user=$(id -un)
    [[ "$user" =~ ^[A-Za-z0-9._-]+$ ]] && eval "real_home=~$user"
  fi
  [[ -n "$real_home" && "$HOME" -ef "$real_home" ]]
}

power_log_link() {
  install_symlink "$DOTS_REPO/bin/power-log.py" "$HOME/.local/bin/power-log"
}

# Copy a rendered unit or agent into place, keeping a backup of a different one.
power_log_copy() {
  cmp -s "$1" "$2" && return 0
  if [[ -e "$2" || -L "$2" ]]; then
    backup_destination_if_needed "$2"
  fi
  mkdir -p "$(dirname -- "$2")" && cp -- "$1" "$2"
}

power_log_setup_linux() {
  systemctl --user show-environment >/dev/null 2>&1 || return 0
  python3 "$DOTS_REPO/bin/power-log.py" probe >/dev/null 2>&1 || return 0
  # A masked timer was turned off by hand.
  [[ "$(systemctl --user is-enabled power-log.timer 2>/dev/null)" != masked ]] || return 0
  local unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user" unit
  power_log_link
  for unit in power-log.service power-log.timer; do
    power_log_copy "$DOTS_REPO/templates/systemd/$unit" "$unit_dir/$unit" || return 1
  done
  { systemctl --user daemon-reload && systemctl --user enable --now power-log.timer; } ||
    warn "power-log: systemd did not enable power-log.timer"
}

power_log_setup_macos() {
  local python="${DOTS_POWER_LOG_PYTHON:-/usr/bin/python3}" label=com.github.akofink.power-log
  # Without the command line tools, running /usr/bin/python3 opens an install dialog.
  xcode-select -p >/dev/null 2>&1 || return 0
  "$python" "$DOTS_REPO/bin/power-log.py" probe >/dev/null 2>&1 || return 0
  local plist="$HOME/Library/LaunchAgents/$label.plist" domain rendered status=0
  domain="gui/$(id -u)"
  rendered=$(mktemp) || return 1
  if sed "s|@HOME@|$HOME|g" "$DOTS_REPO/templates/launchd/$label.plist" >"$rendered"; then
    power_log_load "$rendered" "$plist" "$domain" "$label" || status=1
  else
    status=1
  fi
  rm -f -- "$rendered"
  ((status == 0)) || warn "power-log: launchd agent not installed or not loaded"
}

# Unload a changed job before replacing its file, so that a failure is tried again next run.
power_log_load() {
  local rendered="$1" plist="$2" domain="$3" label="$4"
  power_log_link
  if launchctl print "$domain/$label" >/dev/null 2>&1; then
    ! cmp -s "$rendered" "$plist" || return 0
    launchctl bootout "$domain/$label" || return 1
  fi
  power_log_copy "$rendered" "$plist" && launchctl bootstrap "$domain" "$plist"
}

power_log_setup() {
  power_log_opted_out && return 0
  power_log_real_home || return 0
  case "${DOTS_UNAME:-$(uname)}" in
    Linux) power_log_setup_linux ;;
    Darwin) power_log_setup_macos ;;
  esac
}

power_log_setup || return 1
export POWER_LOG_SETUP_COMPLETE=1
