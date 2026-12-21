#!/usr/bin/env bash
set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
llm_setup="$repo_root/setup/llm.sh"

rg -q 'https://pi\.dev/install\.sh' "$llm_setup"
rg -q 'managed-install\.json' "$llm_setup"
rg -q 'PATH="\$installer_bin:/usr/bin:/bin:/usr/sbin:/sbin" sh "\$install_script"' "$llm_setup"
rg -q 'ln -s "\$node_path" "\$installer_bin/node"' "$llm_setup"
rg -q 'ln -s "\$npm_path" "\$installer_bin/npm"' "$llm_setup"
if rg -q 'install_npm_cli "Pi Coding Agent"' "$llm_setup"; then
  echo 'Pi must not be installed from an unpinned global npm range' >&2
  exit 1
fi

# ensure_pi_link repairs a missing or wrong link without reinstalling.
tmp_home=$(mktemp -d)
trap 'rm -rf "$tmp_home"' EXIT
warn() { printf 'warn: %s\n' "$*" >&2; }
eval "$(sed -n '/^ensure_pi_link() {/,/^}/p' "$llm_setup")"
export HOME="$tmp_home"
if ensure_pi_link 2>/dev/null; then echo 'link without launcher must fail' >&2; exit 1; fi
mkdir -p "$HOME/.pi/agent/bin"
printf '#!/bin/sh\n' >"$HOME/.pi/agent/bin/pi"
chmod +x "$HOME/.pi/agent/bin/pi"
ensure_pi_link >/dev/null
[[ $(readlink "$HOME/.local/bin/pi") == "$HOME/.pi/agent/bin/pi" ]]
ln -sfn /nonexistent "$HOME/.local/bin/pi"
ensure_pi_link >/dev/null
[[ $(readlink "$HOME/.local/bin/pi") == "$HOME/.pi/agent/bin/pi" ]]
rm "$HOME/.local/bin/pi"
printf 'x' >"$HOME/.local/bin/pi"
if ensure_pi_link 2>/dev/null; then echo 'must not replace a regular file' >&2; exit 1; fi
[[ ! -L "$HOME/.local/bin/pi" ]]

printf 'pi-managed-install-test: ok\n'
