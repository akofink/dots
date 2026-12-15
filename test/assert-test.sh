#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
printf 'present\n' > "$tmp/input"

assert_no_match grep -q 'absent' "$tmp/input"

if (
  [[ $(<"$tmp/input") == expected ]] || assertion_failed 'comparison failed'
  echo 'continued after a false comparison'
) > "$tmp/comparison.log" 2>&1; then
  assertion_failed 'a false comparison did not fail the test'
fi
grep -Eq '^assert-test\.sh:[0-9]+: comparison failed$' "$tmp/comparison.log"

if (
  assert_no_match grep -q 'present' "$tmp/input"
  echo 'continued after finding an unwanted match'
) > "$tmp/match.log" 2>&1; then
  assertion_failed 'an unwanted match did not fail the test'
fi
grep -Eq '^assert-test\.sh:[0-9]+: unexpected match:' "$tmp/match.log"

if (
  assert_no_match grep -q 'absent' "$tmp/missing"
  echo 'continued after a search error'
) > "$tmp/error.log" 2>&1; then
  assertion_failed 'a search error did not fail the test'
fi
grep -Eq '^assert-test\.sh:[0-9]+: search failed \(exit 2\):' "$tmp/error.log"

printf 'assert-test: ok\n'
