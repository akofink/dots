#!/usr/bin/env bash
# ShellCheck the given scripts (default: every *.sh in the repository), one process per file in
# parallel. The one lint command: `make check`, and so `make verify` in pre-commit and CI.
# Overrides: SHELLCHECK, SHELLCHECK_ARGS, SHELLCHECK_JOBS. Without the last, the job count is the
# cores free at the start (at least 2), or every core in CI.
set -euo pipefail
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

export SHELLCHECK="${SHELLCHECK:-shellcheck}"
export SHELLCHECK_ARGS="${SHELLCHECK_ARGS:---severity=warning}"
jobs="${SHELLCHECK_JOBS:-$(python3 -c '
import os
cpus = os.cpu_count() or 4
print(cpus if os.environ.get("CI") else max(2, cpus - round(os.getloadavg()[0])))' 2>/dev/null || echo 2)}"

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
# Niced here too: not every caller runs under take-turn.
# Not bare `nice`, which only GNU prints the niceness for.
now=$(python3 -c 'import os; print(os.nice(0))' 2>/dev/null || echo 0)
floor=${TAKE_TURN_NICE:-10}
list "$@" | nice -n "$((now < floor ? floor - now : 0))" xargs -0 -n 1 -P "$jobs" sh -c '
  out=$("$SHELLCHECK" $SHELLCHECK_ARGS "$1" 2>&1)
  status=$?
  [ -z "$out" ] || printf "%s\n" "$out"
  [ "$status" -eq 0 ] || exit 1
' lint-shell
