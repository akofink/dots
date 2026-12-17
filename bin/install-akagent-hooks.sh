#!/usr/bin/env bash
# Point the akagent-cli clone at its tracked hooks, so a push runs the checks GitHub gates
# main on. Its worktrees share the setting; the path is absolute so that one on a branch
# from before the hooks existed still runs them. Idempotent, and silent without a clone.
# Usage: install-akagent-hooks.sh [akagent-cli-repo]
set -uo pipefail
repo=${1:-${DEV_REPOS:-$HOME/dev/repos}/akagent-cli}
hooks="$repo/.githooks"
[[ -d "$repo/.git" && -x "$hooks/pre-push" ]] || exit 0
current=$(git -C "$repo" config --local --get core.hooksPath || true)
[[ "$current" != "$hooks" ]] || exit 0
if [[ -n "$current" ]]; then
  echo "install-akagent-hooks: $repo already has core.hooksPath=$current; leaving it" >&2
  exit 1
fi
git -C "$repo" config --local core.hooksPath "$hooks" || exit 1
echo "install-akagent-hooks: core.hooksPath=$hooks"
