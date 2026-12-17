#!/usr/bin/env bash
# bin/cloud-session-setup.sh turns on akagent-cli's pre-push hook when that clone is attached, and a
# missing clone or installer does not fail it. The other cloud-* scripts are stubs.

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
test_root=$(cd -- "$(mktemp -d)" && pwd -P)
trap 'rm -rf "$test_root"' EXIT

# shellcheck disable=SC2046 # a list of variable names
unset $(git rev-parse --local-env-vars)
export GIT_CONFIG_NOSYSTEM=1

bin="$test_root/bin"
mkdir -p "$bin"
cp "$repo_root/bin/cloud-session-setup.sh" "$repo_root/bin/cloud-lib.sh" "$repo_root/bin/install-akagent-hooks.sh" "$bin/"
printf 'exit 0\n' > "$bin/cloud-link-repos.sh"
printf 'exit 0\n' > "$bin/cloud-scratch-setup.sh"

# session <attach-root> <HOME>
session() {
  status=0
  output=$(env HOME="$2" GIT_CONFIG_GLOBAL="$test_root/gitconfig" bash "$bin/cloud-session-setup.sh" "$1" 2>&1 </dev/null) || status=$?
}
new_clone() {
  git init -q "$1"
  mkdir "$1/.githooks"
  printf '#!/bin/sh\nexit 0\n' > "$1/.githooks/pre-push"
  chmod +x "$1/.githooks/pre-push"
}
hooks_path() {
  git -C "$1" config --local --get core.hooksPath || true
}

mkdir "$test_root/home" "$test_root/absent"
session "$test_root/absent" "$test_root/home"
[[ $status -eq 0 ]] || assertion_failed "a missing akagent-cli clone failed the setup (exit $status): $output"
[[ ! -e "$test_root/absent/akagent-cli" ]] || assertion_failed 'the setup created the clone'

clone="$test_root/present/akagent-cli"
mkdir "$test_root/present"
new_clone "$clone"
session "$test_root/present" "$test_root/home"
[[ $status -eq 0 ]] || assertion_failed "setup with an akagent-cli clone failed (exit $status): $output"
[[ "$(hooks_path "$clone")" == "$clone/.githooks" ]] ||
  assertion_failed "the akagent-cli pre-push hook was not turned on: $output"

# A read-only HOME takes the scratch path, which exits early.
clone="$test_root/scratch/akagent-cli"
mkdir "$test_root/scratch"
new_clone "$clone"
: > "$test_root/not-a-directory"
session "$test_root/scratch" "$test_root/not-a-directory"
[[ $status -eq 0 && "$output" == *'scratch mode'* ]] || assertion_failed "scratch-mode setup failed (exit $status): $output"
[[ "$(hooks_path "$clone")" == "$clone/.githooks" ]] ||
  assertion_failed "scratch mode did not turn on the akagent-cli pre-push hook: $output"

# The installer refusing, or not being there, is reported and is not fatal.
git -C "$clone" config --local core.hooksPath elsewhere
session "$test_root/scratch" "$test_root/home"
[[ $status -eq 0 && "$output" == *'akagent-cli hooks not enabled'* ]] ||
  assertion_failed "a refusing installer was not a reported non-failure (exit $status): $output"
[[ "$(hooks_path "$clone")" == elsewhere ]] || assertion_failed 'an existing core.hooksPath was replaced'

rm "$bin/install-akagent-hooks.sh"
session "$test_root/present" "$test_root/home"
[[ $status -eq 0 && "$output" == *'akagent-cli hooks not enabled'* ]] ||
  assertion_failed "a missing installer was not a reported non-failure (exit $status): $output"

printf 'cloud-session-hooks-test: ok\n'
