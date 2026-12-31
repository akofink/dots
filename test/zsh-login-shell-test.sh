#!/usr/bin/env bash
# setup/zsh.sh runs chsh only when the login shell is not already zsh, on macOS and Linux.
# Every command that could change this machine is stubbed.

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT

home="$tmpdir/home"
stubs="$tmpdir/stubs"
mkdir -p "$home/.oh-my-zsh/custom/plugins/zsh-autosuggestions" "$stubs" "$tmpdir/alias"
touch "$home/.oh-my-zsh/oh-my-zsh.sh"

stub() {
  printf '#!/bin/sh\n%s\n' "$2" >"$stubs/$1"
  chmod +x "$stubs/$1"
}
stub zsh 'exit 0'
# shellcheck disable=SC2016
stub chsh 'echo "$*" >>"$CHSH_LOG"'
# shellcheck disable=SC2016
stub getent '[ -n "$PASSWD_SHELL" ] && echo "tester:x:1000:1000::/home/tester:$PASSWD_SHELL"'
# shellcheck disable=SC2016
stub dscl '[ -n "$DSCL_SHELL" ] && echo "UserShell: $DSCL_SHELL"'
for command in curl git sudo; do stub "$command" 'exit 1'; done
ln -s "$stubs/zsh" "$tmpdir/alias/zsh"

# Prints the chsh arguments, or nothing when chsh did not run.
run_zsh_setup() {
  rm -f "$tmpdir/chsh.log"
  # shellcheck disable=SC2016
  env -i HOME="$home" PATH="$stubs:$PATH" USER=tester DOTS_REPO="$repo_root" \
    REPOS_SETUP_COMPLETE=1 CHSH_LOG="$tmpdir/chsh.log" PASSWD_SHELL= DSCL_SHELL= "$@" \
    bash -c 'set -e; SUDO=(); ZSH_BUILD_DEPS=()
      eval_template() { :; }; install_symlink() { :; }
      source "$DOTS_REPO/setup/zsh.sh"'
  if [[ -f "$tmpdir/chsh.log" ]]; then cat "$tmpdir/chsh.log"; fi
}

changed="-s $stubs/zsh tester"

[[ -z "$(run_zsh_setup PLATFORM=Linux PASSWD_SHELL="$stubs/zsh")" ]] ||
  assertion_failed 'Linux ran chsh although the login shell was zsh'
[[ -z "$(run_zsh_setup PLATFORM=Linux PASSWD_SHELL="$tmpdir/alias/zsh")" ]] ||
  assertion_failed 'Linux ran chsh for another path to the same zsh'
[[ "$(run_zsh_setup PLATFORM=Linux PASSWD_SHELL=/bin/bash SHELL="$stubs/zsh")" == "$changed" ]] ||
  assertion_failed 'Linux did not prefer the passwd shell over $SHELL'
[[ -z "$(run_zsh_setup PLATFORM=Linux SHELL="$stubs/zsh")" ]] ||
  assertion_failed 'Linux ignored $SHELL when the passwd lookup gave nothing'
[[ "$(run_zsh_setup PLATFORM=Linux)" == "$changed" ]] ||
  assertion_failed 'Linux skipped chsh with no known login shell'

[[ -z "$(run_zsh_setup PLATFORM=Darwin DSCL_SHELL="$stubs/zsh" PASSWD_SHELL=/bin/bash)" ]] ||
  assertion_failed 'macOS ran chsh although the login shell was zsh'
[[ "$(run_zsh_setup PLATFORM=Darwin DSCL_SHELL=/bin/bash PASSWD_SHELL="$stubs/zsh")" == "$changed" ]] ||
  assertion_failed 'macOS did not change a different login shell'

# Docker Desktop's Windows credential helper is linked on Linux, where it exists.
helper="$tmpdir/docker-credential-desktop.exe"
printf '#!/bin/sh\n' >"$helper"
chmod +x "$helper"
linked_helper() {
  # shellcheck disable=SC2016
  env -i HOME="$home" PATH="$stubs:$PATH" USER=tester DOTS_REPO="$repo_root" REPOS_SETUP_COMPLETE=1 \
    CHSH_LOG="$tmpdir/chsh.log" PASSWD_SHELL="$stubs/zsh" "$@" bash -c 'set -e; SUDO=(); ZSH_BUILD_DEPS=()
      eval_template() { :; }; install_symlink() { case $2 in *docker*) echo "$1";; esac; }
      source "$DOTS_REPO/setup/zsh.sh"'
}
[[ "$(linked_helper PLATFORM=Linux DOTS_DOCKER_HELPER="$helper")" == "$helper" ]] ||
  assertion_failed 'Linux did not link the Docker credential helper'
[[ -z "$(linked_helper PLATFORM=Linux DOTS_DOCKER_HELPER="$helper.missing")" ]] ||
  assertion_failed 'a missing Docker credential helper was linked'

# A month-old oh-my-zsh is refreshed in place: custom plugins and themes survive, even when the refresh fails.
mkdir -p "$home/.oh-my-zsh/.git"
touch -t 202001010000 "$home/.oh-my-zsh/.git/FETCH_HEAD"
printf 'mine\n' >"$home/.oh-my-zsh/custom/mine.zsh"
run_zsh_setup PLATFORM=Linux PASSWD_SHELL="$stubs/zsh" >/dev/null
[[ -f "$home/.oh-my-zsh/custom/mine.zsh" ]] || assertion_failed 'refreshing oh-my-zsh removed custom files'

# A folder without oh-my-zsh.sh is moved into the backups, never removed.
printf 'mine\n' >"$home/.oh-my-zsh/custom/partial.zsh"
rm "$home/.oh-my-zsh/oh-my-zsh.sh"
# The stubbed installer leaves nothing behind, so the module stops after the move.
# shellcheck disable=SC2016
env -i HOME="$home" PATH="$stubs:$PATH" USER=tester DOTS_REPO="$repo_root" DOTS_BACKUP_DIR="$tmpdir/backups" \
  REPOS_SETUP_COMPLETE=1 ENV_SETUP_COMPLETE=1 PLATFORM=Linux \
  bash -c 'set -e; SUDO=(); ZSH_BUILD_DEPS=()
    source "$DOTS_REPO/setup/util.sh"
    source "$DOTS_REPO/setup/zsh.sh"' >/dev/null 2>&1 || :
grep -qrx mine "$tmpdir/backups" || assertion_failed 'a partial oh-my-zsh folder was removed with its custom files'
[[ ! -e "$home/.oh-my-zsh/custom/partial.zsh" ]] || assertion_failed 'the partial folder was not moved aside'
