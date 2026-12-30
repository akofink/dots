#!/usr/bin/env bash

set -u

results=()
failed=0

run_step() {
  local name="$1"
  shift

  printf '→ %s\n' "$name"
  if "$@"; then
    results+=("$name: OK")
  else
    local status=$?
    results+=("$name: FAILED (exit $status)")
    failed=1
  fi
}

update_brew() {
  if ! command -v brew >/dev/null 2>&1; then
    # Linux machines normally use apt instead of Homebrew.
    if [[ "$(uname -s)" == Linux ]]; then
      echo "Homebrew not installed; skipping"
      return 0
    fi
    echo "Homebrew is not installed or not on PATH" >&2
    return 1
  fi
  brew update && brew upgrade
}

# On by default. A server whose services must not be upgraded unattended sets DOTS_APT_UPGRADE=0,
# in the environment or machine.env; the warmup can start from a shell that never read that file.
apt_upgrade_wanted() {
  local value="${DOTS_APT_UPGRADE:-}"
  local machine_env="${DOTS_MACHINE_ENV_FILE:-$HOME/.config/dots/machine.env}"
  if [[ -z "$value" && -r "$machine_env" ]]; then
    # shellcheck source=/dev/null
    # Read whatever the file returns or leaves unset, or the opt-out would fail open.
    value=$(set +eu; source "$machine_env" >/dev/null; printf '%s' "${DOTS_APT_UPGRADE:-}")
  fi
  [[ "$value" != 0 ]]
}

update_apt() {
  [[ "${MACHINE_CLASS:-personal}" != work ]] || return 0
  command -v apt-get >/dev/null 2>&1 || return 0
  if ! apt_upgrade_wanted; then
    echo "APT upgrade turned off on this host (DOTS_APT_UPGRADE=0)"
    return 0
  fi
  sudo -n apt-get update && sudo -n apt-get -y upgrade
}

# Installs what is missing or off its pin; offline when there is nothing to do.
ensure_bundled_npm_clis() {
  command -v npm >/dev/null 2>&1 || return 0
  local source_path=${BASH_SOURCE[0]} target
  # akupdate is usually a symlink in ~/.local/bin.
  while [[ -L "$source_path" ]]; do
    target=$(readlink "$source_path") || return 1
    [[ "$target" == /* ]] || target="$(dirname -- "$source_path")/$target"
    source_path=$target
  done
  # shellcheck source=setup/npm-clis.sh
  source "$(dirname -- "$source_path")/../setup/npm-clis.sh" || return 1
  install_bundled_npm_clis
}

update_npm_globals() {
  command -v npm >/dev/null 2>&1 || return 0
  local result=0
  npm update -g --no-fund --no-audit || result=1
  # `npm update -g` takes pinned packages to their latest release.
  ensure_bundled_npm_clis || result=1
  return "$result"
}

update_uv_tools() {
  command -v uv >/dev/null 2>&1 || return 0
  uv tool upgrade --all
}

update_rustup() {
  command -v rustup >/dev/null 2>&1 || return 0
  rustup update
}

update_cargo_crates() {
  command -v cargo >/dev/null 2>&1 || return 0
  local crates
  # `cargo install --list` prints "name vX.Y.Z:" for registry crates; skip
  # path/git installs, which cannot be refreshed from the registry by name.
  crates=$(cargo install --list | sed -n 's/^\([^ ]*\) v[^ ]*:$/\1/p')
  [[ -n "$crates" ]] || return 0
  # shellcheck disable=SC2086
  cargo install --locked $crates
}

update_llm_clis() {
  local result=0
  pi update --all || result=1
  claude update || result=1
  codex update || result=1
  return "$result"
}

print_summary() {
  printf '\nUpdate summary:\n'
  printf '  %s\n' "${results[@]}"
}

main() {
  case "${1:-}" in
    --warmup-npm-clis)
      run_step "Bundled npm CLIs" ensure_bundled_npm_clis
      print_summary
      return "$failed"
      ;;
    --warmup-daily)
      run_step "LLM CLIs" update_llm_clis
      print_summary
      return "$failed"
      ;;
    --warmup-weekly)
      if [[ "${MACHINE_CLASS:-personal}" == work ]]; then
        results+=("Package updates: deferred by work machine policy")
      else
        run_step "Homebrew packages" update_brew
        run_step "APT packages" update_apt
        run_step "npm globals" update_npm_globals
        run_step "uv tools" update_uv_tools
        run_step "Rust toolchains" update_rustup
        run_step "Cargo crates" update_cargo_crates
      fi
      print_summary
      return "$failed"
      ;;
    --help)
      printf 'Usage: %s [--warmup-npm-clis|--warmup-daily|--warmup-weekly]\n' "$0"
      return 0
      ;;
  esac
  run_step "Homebrew packages" update_brew
  run_step "APT packages" update_apt
  run_step "uv tools" update_uv_tools
  run_step "Rust toolchains" update_rustup
  run_step "Cargo crates" update_cargo_crates
  run_step "Pi and extensions" pi update --all
  run_step "Claude Code" claude update
  run_step "Codex" codex update

  if [[ "${MACHINE_CLASS:-personal}" == "work" ]]; then
    run_step "Atlas CLI" atlas update
    run_step "Atlas plugins" atlas plugin update --all
  fi

  print_summary
  return "$failed"
}

main "$@"
