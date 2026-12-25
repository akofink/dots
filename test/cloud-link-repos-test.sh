#!/usr/bin/env bash
# cloud-link-repos.sh removes a duplicate clone only when nothing in it could be lost.
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
scratch=$(mktemp -d "${TMPDIR:-/tmp}/cloud-link-test.XXXXXXXX")
trap 'rm -rf "$scratch"' EXIT
export HOME="$scratch/home" GIT_CONFIG_NOSYSTEM=1 GIT_CONFIG_GLOBAL="$scratch/gitconfig"
git config --global user.email test@example.com
git config --global user.name test
git config --global init.defaultBranch main
mkdir -p "$HOME"
git init -q --bare "$scratch/origin.git"
git clone -q "$scratch/origin.git" "$scratch/seed" 2>/dev/null
printf 'local.env\n' > "$scratch/seed/.gitignore"
git -C "$scratch/seed" add .gitignore
git -C "$scratch/seed" commit -qm initial
git -C "$scratch/seed" push -q origin HEAD

# link <case>: an attached clone and a duplicate under DEV_REPOS; the caller has already shaped the duplicate.
prepare() {
  attach="$scratch/$1/attach" repos="$scratch/$1/repos"
  mkdir -p "$attach" "$repos"
  git clone -q "$scratch/origin.git" "$attach/foo"
  git clone -q "$scratch/origin.git" "$repos/foo"
}
link() {
  DEV_REPOS="$repos" bash "$repo_root/bin/cloud-link-repos.sh" "$attach" >"$scratch/out" 2>&1
}
kept() {
  if link; then assertion_failed "$1: reported success"; fi
  [[ ! -L "$repos/foo" && -e "$repos/foo/$2" ]] || assertion_failed "$1: the duplicate was removed"
}

prepare ignored
printf 'secret\n' > "$repos/foo/local.env"
kept 'an ignored file' local.env

prepare stash
printf 'stashed\n' >> "$repos/foo/.gitignore"
git -C "$repos/foo" stash -q
kept 'a stash' .git/refs/stash

prepare detached
git -C "$repos/foo" switch -q --detach
git -C "$repos/foo" commit -q --allow-empty -m detached
kept 'a detached commit' .gitignore

prepare worktree
git -C "$repos/foo" worktree add -q --detach "$scratch/worktree/linked"
kept 'a linked worktree' .gitignore

prepare plain
rm -rf "$repos/foo"
mkdir "$repos/foo"
printf 'mine\n' > "$repos/foo/mine"
kept 'a folder that is not a checkout' mine

# The attach root is DEV_REPOS itself: the "duplicate" is the clone.
prepare same
repos=$attach
link || assertion_failed 'attach root equal to DEV_REPOS failed'
[[ ! -L "$attach/foo" && -e "$attach/foo/.gitignore" ]] || assertion_failed 'the attached clone removed itself'

prepare clean
link || assertion_failed "a clean, pushed duplicate was refused: $(<"$scratch/out")"
[[ -L "$repos/foo" && "$repos/foo" -ef "$attach/foo" ]] || assertion_failed 'a clean duplicate was not linked'

printf 'cloud-link-repos-test: ok\n'
