#!/usr/bin/env bash

# hc (herdr-core): install it where no app brought it, and on a headless Linux host start its core at
# boot, so kept agent terminals come back without anyone signing in.
# Work machines are left out: software there comes through company channels (checked 2026-12-30).
if [[ -n "${HC_SETUP_COMPLETE:-}" ]]; then
  return
fi

script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=setup/home-guard.sh
source "$script_dir/home-guard.sh"
dots_home_guard "$(cd -- "$script_dir/.." && pwd)"

if [[ -z "${UTIL_SETUP_COMPLETE:-}" ]]; then
  # Needs no packages, so it skips env.sh's package step and its sudo prompt.
  # shellcheck source=setup/util.sh
  # ENV_ONLY still reads machine.env and classifies the machine.
  DOTS_SETUP_ENV_ONLY=1 source "$script_dir/util.sh"
fi

hc_install() {
  if command -v hc >/dev/null 2>&1 || [[ -x "$HOME/.local/bin/herdr-core" ]]; then
    return 0
  fi
  local installer
  installer=$(mktemp) || { warn "Unable to create a temporary hc installer"; return 0; }
  # The official installer picks the static build for this machine and checks its checksum.
  if ! curl -fsSL https://releases.herdr.dev/core/install.sh -o "$installer" || ! sh "$installer"; then
    warn "Unable to install hc; see https://github.com/herdrdev/herdr-core#install"
  fi
  rm -f "$installer"
}

# On by default; DOTS_HC_BOOT=0, in the environment or machine.env, leaves a host out.
# Not under WSL: the Windows app starts the core there with the interop variables, which a core
# started by systemd would lack. Not on macOS: agents there read the login keychain, which needs a
# signed-in session. Both checked 2026-12-30.
hc_boot_wanted() {
  local value="${DOTS_HC_BOOT:-}"
  local machine_env="${DOTS_MACHINE_ENV_FILE:-$HOME/.config/dots/machine.env}"
  [[ "$(uname)" == Linux ]] || return 1
  ! grep -qsi microsoft "${DOTS_PROC_VERSION:-/proc/version}" || return 1
  if [[ -z "${DOTS_HC_BOOT+x}" && -r "$machine_env" ]]; then
    # shellcheck source=/dev/null
    value=$(source "$machine_env" >/dev/null && printf '%s' "${DOTS_HC_BOOT:-}")
  fi
  [[ "$value" != 0 ]]
}

hc_boot() {
  local unit=hc-core.service user
  local unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  hc_boot_wanted || return 0
  [[ -x "$HOME/.local/bin/herdr-core" ]] || return 0
  if ! systemctl --user show-environment >/dev/null 2>&1; then
    warn "No systemd user session; hc will not start at boot"
    return 0
  fi
  mkdir -p "$unit_dir"
  if ! cmp -s "$DOTS_REPO/templates/systemd/$unit" "$unit_dir/$unit"; then
    if [[ -e "$unit_dir/$unit" || -L "$unit_dir/$unit" ]]; then
      backup_destination_if_needed "$unit_dir/$unit"
    fi
    cp -- "$DOTS_REPO/templates/systemd/$unit" "$unit_dir/$unit" || return 1
  fi
  systemctl --user daemon-reload && systemctl --user enable --now "$unit" ||
    warn "Unable to enable $unit"
  # Without lingering the user manager, and so this unit, waits for a sign-in.
  user=$(id -un)
  [[ "$(loginctl show-user "$user" --property=Linger 2>/dev/null)" == Linger=yes ]] && return 0
  loginctl enable-linger "$user" 2>/dev/null || sudo -n loginctl enable-linger "$user" ||
    warn "Unable to enable lingering; run: sudo loginctl enable-linger $user"
}

if [[ "${MACHINE_CLASS:-personal}" != work ]]; then
  hc_install
  hc_boot || return 1
fi
export HC_SETUP_COMPLETE=1
