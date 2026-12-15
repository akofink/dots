#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
primary="$tmp/primary"
worktree="$tmp/worktree"
home="$tmp/home"
mkdir -p "$primary" "$worktree" "$home"
git -C "$primary" init -q
git -C "$worktree" init -q
printf 'preserve-me\n' > "$home/.gitconfig"

output=$(HOME="$home" DEV_REPOS="$tmp" DOTS_PRIMARY_REPO="$primary" DOTS_REPO="$worktree" \
  GIT_SETUP_COMPLETE=1 bash -c 'source "$1/setup/repos.sh"' _ "$repo_root" 2>&1) && {
  echo "expected worktree setup to be refused" >&2
  exit 1
}
[[ "$output" == *"Refusing to render machine config"* ]] ||
  assertion_failed 'setup did not report that machine config rendering was refused'
[[ "$output" == *"primary dots clone"* ]] ||
  assertion_failed 'setup did not say that the primary dots clone is required'
[[ "$(<"$home/.gitconfig")" == "preserve-me" ]] ||
  assertion_failed 'setup changed the Git configuration despite refusing the worktree'
printf 'setup/repos.sh refuses non-primary checkouts before rendering machine config\n'
