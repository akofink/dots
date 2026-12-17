#!/usr/bin/env bash
set -u

# Usage: dots-warmup.sh [setup|update]; no argument runs both.
stage=${1:-all}
case "$stage" in
  setup|update|all) ;;
  *) printf 'Unknown warmup stage: %s\n' "$stage" >&2; exit 2 ;;
esac

repo=${DOTS_REPO:-"$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"}
state_root=${XDG_STATE_HOME:-"$HOME/.local/state"}/dots-warmup
now=${DOTS_WARMUP_NOW:-$(date +%s)}
if [[ ! "$now" =~ ^[0-9]+$ ]]; then
  printf 'Invalid warmup clock value\n' >&2
  exit 2
fi
updater=${DOTS_WARMUP_UPDATER:-"$repo/bin/akupdate.sh"}
mkdir -p "$state_root" || exit 1
status=0

run_gate() {
  local cadence=$1 interval=$2 stamp="$state_root/$1"
  if [[ -r "$stamp" ]]; then
    local previous
    previous=$(<"$stamp")
    [[ "$previous" =~ ^[0-9]+$ ]] || previous=0
    (( now - previous < interval )) && return 0
  fi
  if "$updater" "--warmup-$cadence"; then
    local tmp="$stamp.tmp.$$"
    if ! printf '%s\n' "$now" > "$tmp" || ! mv -f "$tmp" "$stamp"; then
      rm -f "$tmp"
      status=1
    fi
  else
    status=1
  fi
}

setup_command=${DOTS_WARMUP_SETUP:-"$repo/setup.sh"}
if [[ "$stage" != update ]]; then
  "$setup_command" --changed || status=1
fi
# The default updater upgrades machine-wide packages, whatever HOME is, so only a run with the
# account's own HOME reaches it. DOTS_REAL_HOME is for tests.
updates_allowed() {
  [[ -z "${DOTS_WARMUP_UPDATER:-}" ]] || return 0
  local user real_home=${DOTS_REAL_HOME:-}
  if [[ -z "$real_home" ]]; then
    user=$(id -un)
    [[ "$user" =~ ^[A-Za-z0-9._-]+$ ]] && eval "real_home=~$user"
    [[ -d "$real_home" ]] || return 0
  fi
  [[ "$HOME" -ef "$real_home" ]] && return 0
  printf 'Skipping updates: HOME=%s is not the real home\n' "$HOME" >&2
  return 1
}
if [[ "$stage" != setup ]] && updates_allowed; then
  # No cadence or stamp: it is offline when nothing is missing, and a failed install is retried
  # by the next warmup.
  "$updater" --warmup-npm-clis || status=1
  run_gate daily 86400
  if [[ "${MACHINE_CLASS:-personal}" != work ]]; then
    run_gate weekly 604800
  fi
fi
if (( status != 0 )); then
  printf 'Warmup failed; see %s\n' "${DOTS_WARMUP_LOG:-$state_root/warmup.log}" > "$state_root/failure"
fi
exit "$status"
