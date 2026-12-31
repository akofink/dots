#!/usr/bin/env bash

# Install the system timer that drops the clean file cache when Windows runs low on memory
# (bin/drop-cache.py), on every WSL2 host with systemd. Left out elsewhere (checked 2026-12-31):
# native Linux and macOS have no Windows host to give memory back to, and WSL1 has no Linux kernel
# or cache of its own. Never prompts: without passwordless sudo it says so and installs nothing.
# It removes nothing. To turn it off, stop and then mask dots-drop-cache.timer (README.md); setup
# leaves a masked timer alone.
if [[ -n "${DROP_CACHE_SETUP_COMPLETE:-}" ]]; then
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

drop_cache_setup() {
  local release="${DOTS_PROC_OSRELEASE:-/proc/sys/kernel/osrelease}"
  grep -qsi 'microsoft.*wsl2' "$release" || return 0
  if [[ ! -d "${DOTS_SYSTEMD_RUNTIME:-/run/systemd/system}" || ! -x /usr/bin/python3 ]]; then
    warn "drop-cache needs systemd and /usr/bin/python3; not installed"
    return 0
  fi

  # DOTS_SYSTEM_ROOT is for tests.
  local root="${DOTS_SYSTEM_ROOT:-}" timer=dots-drop-cache.timer
  local units="$root/usr/local/lib/systemd/system" tool="$root/usr/local/libexec/dots/drop-cache"
  local from=("$DOTS_REPO/bin/drop-cache.py" "$DOTS_REPO/templates/systemd/dots-drop-cache.service"
    "$DOTS_REPO/templates/systemd/$timer")
  local to=("$tool" "$units/dots-drop-cache.service" "$units/$timer")
  local i stale=() state
  for i in "${!from[@]}"; do
    cmp -s "${from[i]}" "${to[i]}" || stale+=("$i")
  done
  state=$(systemctl is-enabled "$timer" 2>/dev/null)
  [[ ${#stale[@]} -gt 0 || ( "$state" != enabled && "$state" != masked* ) ]] || return 0

  local as_root=()
  if [[ $EUID != 0 ]]; then
    if ! sudo -n true </dev/null 2>/dev/null; then
      warn "drop-cache needs passwordless sudo to install; run: sudo -v && ./setup.sh --only drop-cache"
      return 0
    fi
    as_root=(sudo -n)
  fi
  # A refused step (a narrower sudo rule) must not stop the rest of setup.
  local mode
  for i in "${stale[@]}"; do
    mode=0644
    [[ "$i" != 0 ]] || mode=0755
    "${as_root[@]}" install -D -m "$mode" "${from[i]}" "${to[i]}" || { warn "drop-cache: could not install ${to[i]}"; return 0; }
  done
  "${as_root[@]}" systemctl daemon-reload || { warn "drop-cache: daemon-reload failed"; return 0; }
  [[ "$state" == masked* ]] || "${as_root[@]}" systemctl enable --now "$timer" ||
    warn "drop-cache: could not enable $timer"
}

drop_cache_setup || return 1
export DROP_CACHE_SETUP_COMPLETE=1
