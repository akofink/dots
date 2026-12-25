#!/usr/bin/env bash
# An agent's `zsh -c` passes an unmatched glob to the command; every other shell keeps zsh's error.

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"

if ! zsh_bin=$(command -v zsh); then
  printf 'zshenv-agent-glob-test: skipped (zsh not installed)\n'
  exit 0
fi
test_root=$(mktemp -d)
trap 'rm -rf "$test_root"' EXIT
cp "$repo_root/templates/.zshenv" "$test_root/.zshenv"
printf 'print -r -- "$options[nomatch]"\n' > "$test_root/script.zsh"
cd "$test_root"

# run_zsh <marker assignment> <zsh arguments...>: zsh reads the template as its own .zshenv.
run_zsh() {
  local marker=$1
  shift
  env -i HOME="$test_root" PATH=/usr/bin:/bin "$marker" "$zsh_bin" -d "$@" 2>&1
}

for marker in CLAUDECODE=1 CODEX_THREAD_ID=test; do
  for flags in -c -lc; do
    readback=$(run_zsh "$marker" "$flags" "printf '%s\n' --include=*.none; print after") ||
      assertion_failed "$marker zsh $flags failed: $readback"
    [[ "$readback" == $'--include=*.none\nafter' ]] ||
      assertion_failed "$marker zsh $flags did not pass the glob through: $readback"
  done
  # The command's own failure is what the agent sees.
  if run_zsh "$marker" -c 'ls no-such-*' > /dev/null; then
    assertion_failed "$marker: ls of an unmatched glob succeeded"
  fi
  [[ "$(run_zsh "$marker" -ic 'print -r -- "$options[nomatch]"')" == on ]] ||
    assertion_failed "$marker: an interactive shell lost nomatch"
  [[ "$(printf 'print -r -- "nomatch=$options[nomatch]"\n' | run_zsh "$marker" -i)" == *nomatch=on* ]] ||
    assertion_failed "$marker: an interactive shell reading input lost nomatch"
  [[ "$(run_zsh "$marker" script.zsh)" == on ]] ||
    assertion_failed "$marker: a zsh script lost nomatch"
done

for flags in -c -lc -ic; do
  [[ "$(run_zsh UNMARKED=1 "$flags" 'print -r -- "$options[nomatch]"')" == on ]] ||
    assertion_failed "without an agent marker, zsh $flags lost nomatch"
done

printf 'zshenv-agent-glob-test: ok\n'
