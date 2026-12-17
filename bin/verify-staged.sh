#!/usr/bin/env bash
# Run `make verify`, the target GitHub Actions runs, on exactly what is about to be committed: the
# index is exported to a scratch directory, so unstaged and untracked files can neither pass nor
# fail it. Called by pre-commit. Rebases (syncdots' included), merges and cherry-picks do not run
# pre-commit; GitHub Actions is the check for their results.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

# Outside the system temp directory, where Codex refuses helper binaries.
parent="${XDG_CACHE_HOME:-$HOME/.cache}"
if ! mkdir -p "$parent" 2>/dev/null || [[ ! -w "$parent" ]]; then
  parent="$(git rev-parse --absolute-git-dir)"
fi
snapshot=$(mktemp -d "$parent/dots-verify.XXXXXXXX")
trap 'rm -rf "$snapshot"' EXIT
git checkout-index --all --prefix="$snapshot/"
# Hook-scoped Git variables must not reach the tests, which create their own repositories.
# shellcheck disable=SC2046 # variable names contain no spaces
unset $(git rev-parse --local-env-vars)

if command -v make >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1; then
  # Wait for the slot out here, so a waiting run is told this checkout and not the snapshot.
  slot=()
  [[ ! -x "$snapshot/bin/heavy-slot" ]] || slot=("$snapshot/bin/heavy-slot")
  ${slot[@]+"${slot[@]}"} make -C "$snapshot" --no-print-directory verify </dev/null
else
  bash "$snapshot/bin/lint-shell.sh"
  echo 'NOT RUN: make or python3 missing: every test (GitHub Actions still runs them)' >&2
fi
