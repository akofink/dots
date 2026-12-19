#!/usr/bin/env bash

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
codex_bin=${CODEX_BIN:-codex}
# Codex rejects helper paths under the system temporary directory.
tmpdir=$(mktemp -d "$repo_root/test/.codex-features.XXXXXXXX")
trap 'rm -rf "$tmpdir"' EXIT
cp "$repo_root/templates/dot_codex/config.toml" "$tmpdir/config.toml"

# Both keys must come from the template itself, not from a per-launch override.
check_feature() {
  local name="$1" expected="$2" line
  line=$(CODEX_HOME="$tmpdir" "$codex_bin" features list 2>/dev/null | awk -v n="$name" '$1 == n { print }')
  if [[ -z "$line" ]]; then
    printf 'Codex did not list feature %s\n' "$name" >&2
    return 1
  fi
  if [[ "${line##* }" != "$expected" ]]; then
    printf 'Expected %s=%s from the template, got: %s\n' "$name" "$expected" "$line" >&2
    return 1
  fi
}

check_feature daemon_auto_start false
check_feature omit_skill_descriptions false
echo 'codex-features-test: ok'
