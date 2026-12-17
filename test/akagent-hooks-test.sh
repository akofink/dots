#!/usr/bin/env bash
# bin/install-akagent-hooks.sh turns on akagent-cli's tracked pre-push hook for the clone and its worktrees.

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
test_root=$(mktemp -d)
trap 'rm -rf "$test_root"' EXIT

# shellcheck disable=SC2046 # a list of variable names
unset $(git rev-parse --local-env-vars)
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_NOSYSTEM=1
export GIT_AUTHOR_NAME=test GIT_AUTHOR_EMAIL=test@example.invalid
export GIT_COMMITTER_NAME=test GIT_COMMITTER_EMAIL=test@example.invalid

install() {
  DEV_REPOS="$test_root" bash "$repo_root/bin/install-akagent-hooks.sh" 2>&1
}

clone="$test_root/akagent-cli"
output=$(install) || assertion_failed 'an absent clone was an error'
[[ -z "$output" ]] || assertion_failed "an absent clone was not quiet: $output"
[[ ! -e "$clone" ]] || assertion_failed 'the installer created the clone'

git init -q -b main "$clone"
git -C "$clone" commit -q --allow-empty -m before
git -C "$clone" branch before-hooks
output=$(install) || assertion_failed 'a clone without the hook was an error'
[[ -z "$output" ]] || assertion_failed "a clone without the hook was not quiet: $output"
[[ -z "$(git -C "$clone" config --local --get core.hooksPath || true)" ]] ||
  assertion_failed 'core.hooksPath was set for a clone without the hook'

mkdir "$clone/.githooks"
printf '#!/bin/sh\necho hook ran >&2\nexit 1\n' > "$clone/.githooks/pre-push"
chmod +x "$clone/.githooks/pre-push"
git -C "$clone" add .githooks
git -C "$clone" commit -q -m hooks
install > /dev/null || assertion_failed 'enabling the hook failed'
[[ "$(git -C "$clone" config --local --get core.hooksPath)" == "$clone/.githooks" ]] ||
  assertion_failed 'core.hooksPath does not point at the tracked hooks'

output=$(install) || assertion_failed 'a rerun failed'
[[ -z "$output" ]] || assertion_failed "a rerun was not quiet: $output"

# A worktree on a branch from before the hooks existed still runs them.
git init -q --bare "$test_root/remote.git"
git -C "$clone" worktree add -q "$test_root/worktree" before-hooks
if output=$(git -C "$test_root/worktree" push "$test_root/remote.git" HEAD:main 2>&1); then
  assertion_failed 'a push from a worktree was not blocked by the hook'
fi
[[ "$output" == *'hook ran'* ]] || assertion_failed "the hook did not run from a worktree: $output"

git -C "$clone" config --local core.hooksPath elsewhere
if install > /dev/null; then
  assertion_failed 'a different core.hooksPath was not reported'
fi
[[ "$(git -C "$clone" config --local --get core.hooksPath)" == elsewhere ]] ||
  assertion_failed 'a different core.hooksPath was replaced'

printf 'akagent-hooks-test: ok\n'
