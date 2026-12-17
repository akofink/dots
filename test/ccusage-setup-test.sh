#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
npm_clis="$repo_root/setup/npm-clis.sh"

eval "$(awk '/^install_npm_cli[(][)] [{]/,/^}/ {print} /^install_ccusage[(][)] [{]/,/^}/ {print}' "$npm_clis")"
# Isolate the test from any globally installed ccusage or real registry access.
# shellcheck disable=SC2123
PATH=/nonexistent
warn() { printf '%s\n' "$*" >&2; }
npm() {
  [[ "$*" == 'install -g --ignore-scripts --min-release-age=0 --no-fund --no-audit --loglevel=error --progress=false ccusage@20.1.3' ]]
}

install_ccusage
ccusage() { :; }
npm() { return 1; }
install_ccusage
printf 'ccusage-setup-test: ok\n'
