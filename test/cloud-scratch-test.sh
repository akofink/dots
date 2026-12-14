#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
mkdir -p "$tmp/root/dots/bin"
cp "$repo_root/bin/notes-task.py" "$tmp/root/dots/bin/"

# Read-only HOME: scratch mode builds env.sh and a notes-task wrapper without touching HOME.
CLOUD_SCRATCH="$tmp/scratch" HOME=/proc bash "$repo_root/bin/cloud-scratch-setup.sh" "$tmp/root" >/dev/null
[[ -f "$tmp/scratch/env.sh" ]] || assertion_failed 'scratch setup did not write env.sh'
grep -q "NOTES_REPO='$tmp/root/notes'" "$tmp/scratch/env.sh"
grep -q 'GIT_CONFIG_KEY_0=commit.gpgsign' "$tmp/scratch/env.sh"
[[ -x "$tmp/scratch/bin/notes-task" ]] ||
  assertion_failed 'scratch setup did not make the notes-task wrapper executable'
out=$("$tmp/scratch/bin/notes-task" --help)
grep -q 'usage: notes-task' <<<"$out"

# Signing is off through the environment, not a config file.
(
  source "$tmp/scratch/env.sh"
  [[ "$(git config commit.gpgsign)" == false ]] || assertion_failed 'scratch mode did not disable commit signing'
)

printf 'cloud-scratch-test: ok\n'
