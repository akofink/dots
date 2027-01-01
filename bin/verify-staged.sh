#!/usr/bin/env bash
# Run `make verify`, the target GitHub Actions runs, on exactly what is about to be committed: the
# index is exported to a scratch directory, so unstaged and untracked files can neither pass nor
# fail it. Called by pre-commit. Rebases (syncdots' included), merges and cherry-picks do not run
# pre-commit; GitHub Actions is the check for their results.
set -euo pipefail
cd "$(git rev-parse --show-toplevel)"

# A shell that a program started on macOS can have /usr/bin ahead of Homebrew, rbenv and ~/.local/bin,
# and Apple's Ruby and Python, or another tmux, fail tests or leave them out. Whichever of these
# exist go ahead of the caller's PATH; the rbenv shim picks the version.
if [[ "$OSTYPE" == darwin* ]]; then
  for dir in /opt/homebrew/bin "$HOME/.local/bin" "$HOME/.rbenv/shims"; do
    [[ ! -d "$dir" ]] || PATH="$dir:$PATH"
  done
  export PATH
fi

# Outside the system temp directory, where Codex refuses helper binaries.
parent="${XDG_CACHE_HOME:-$HOME/.cache}"
if ! mkdir -p "$parent" 2>/dev/null || [[ ! -w "$parent" ]]; then
  parent="$(git rev-parse --absolute-git-dir)"
fi
snapshot=$(mktemp -d "$parent/dots-verify.XXXXXXXX")
trap 'rm -rf "$snapshot"' EXIT
git checkout-index --all --prefix="$snapshot/"
# Decided here: the snapshot has no Git. Against where this branch left origin/main, so a commit that
# only follows a notes-task.py change on the branch still counts.
export DOTS_NOTES_TASK_CHANGED=1
if base=$(git merge-base HEAD origin/main 2>/dev/null) && git diff --cached --quiet "$base" -- bin/notes-task.py; then
  DOTS_NOTES_TASK_CHANGED=0
fi
# Hook-scoped Git variables must not reach the tests, which create their own repositories.
# shellcheck disable=SC2046 # variable names contain no spaces
unset $(git rev-parse --local-env-vars)

if command -v make >/dev/null 2>&1 && command -v python3 >/dev/null 2>&1; then
  make -C "$snapshot" --no-print-directory verify </dev/null
else
  bash "$snapshot/bin/lint-shell.sh"
  echo 'NOT RUN: make or python3 missing: every test (GitHub Actions still runs them)' >&2
fi
