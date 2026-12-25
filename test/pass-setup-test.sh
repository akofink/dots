#!/usr/bin/env bash
# setup/pass.sh resets only a store it has just created, wherever `pass` keeps it.
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT
mkdir -p "$tmpdir/home" "$tmpdir/stubs" "$tmpdir/store"
# shellcheck disable=SC2016
printf '#!/bin/sh\necho "$*" >>"$PASS_LOG"\n' >"$tmpdir/stubs/pass"
chmod +x "$tmpdir/stubs/pass"

env -i HOME="$tmpdir/home" PATH="$tmpdir/stubs:$PATH" PASS_LOG="$tmpdir/log" PASSWORD_STORE_DIR="$tmpdir/store" \
  bash "$repo_root/setup/pass.sh"
[[ ! -e "$tmpdir/log" ]] || assertion_failed "an existing store was touched: $(<"$tmpdir/log")"

env -i HOME="$tmpdir/home" PATH="$tmpdir/stubs:$PATH" PASS_LOG="$tmpdir/log" \
  bash "$repo_root/setup/pass.sh"
grep -qx 'git reset --hard origin/main' "$tmpdir/log" || assertion_failed 'a new store was not set up'

printf 'pass-setup-test: ok\n'
