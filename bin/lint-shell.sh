#!/usr/bin/env bash
# ShellCheck the given scripts (default: every *.sh in the repository), one process per file in
# parallel. The one lint command for `make check`, both pre-commit paths, pre-push and CI.
# Overrides: SHELLCHECK, SHELLCHECK_ARGS, SHELLCHECK_JOBS.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

export SHELLCHECK="${SHELLCHECK:-shellcheck}"
export SHELLCHECK_ARGS="${SHELLCHECK_ARGS:---severity=warning}"
jobs="${SHELLCHECK_JOBS:-$(getconf _NPROCESSORS_ONLN 2>/dev/null || echo 4)}"

if ! command -v "$SHELLCHECK" >/dev/null 2>&1; then
  echo "lint-shell: $SHELLCHECK is required (apt, brew or pip install shellcheck-py)" >&2
  exit 1
fi

list() {
  if (($#)); then
    printf '%s\0' "$@"
  else
    find . -type f -name '*.sh' -not -path './.git/*' -print0
  fi
}

if (($# == 0)) && [[ -z "$(find . -type f -name '*.sh' -not -path './.git/*' -print | head -n 1)" ]]; then
  echo 'No shell scripts found to lint.'
  exit 0
fi

# Buffer each file's report so parallel output does not interleave. xargs exits nonzero when any
# invocation does.
# shellcheck disable=SC2016 # expanded by the child shell
list "$@" | xargs -0 -n 1 -P "$jobs" sh -c '
  out=$("$SHELLCHECK" $SHELLCHECK_ARGS "$1" 2>&1)
  status=$?
  [ -z "$out" ] || printf "%s\n" "$out"
  [ "$status" -eq 0 ] || exit 1
' lint-shell
