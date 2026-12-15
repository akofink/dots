#!/usr/bin/env bash

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
test_root=$(mktemp -d)
trap 'rm -rf "$test_root"' EXIT

home="$test_root/home"
nvm_dir="$home/.nvm"
mkdir -p \
  "$nvm_dir/alias/lts" \
  "$nvm_dir/versions/node/v12.22.12/bin" \
  "$nvm_dir/versions/node/v24.14.1/bin" \
  "$home/.local/bin"
printf 'lts/*\n' > "$nvm_dir/alias/default"
printf 'lts/krypton\n' > "$nvm_dir/alias/lts/*"
printf 'v24.15.0\n' > "$nvm_dir/alias/lts/krypton"
printf '#!/bin/sh\nprintf stale\\n\n' > "$nvm_dir/versions/node/v24.14.1/bin/pi"
printf '#!/bin/sh\nprintf managed\\n\n' > "$home/.local/bin/pi"
chmod +x "$nvm_dir/versions/node/v24.14.1/bin/pi" "$home/.local/bin/pi"

if ! zsh_bin=$(command -v zsh); then
  printf 'zshenv-nvm-default-test: skipped (zsh not installed)\n'
  exit 0
fi
readback=$(env -i \
  HOME="$home" \
  NVM_DIR="$nvm_dir" \
  PATH="/usr/bin:/bin" \
  "$zsh_bin" -dfc 'source "$1/templates/.zshenv"; print -rl -- "${path[@]}"; command -v pi' zsh "$repo_root")
[[ "${readback%%$'\n'*}" == "$home/.local/bin" ]] ||
  assertion_failed 'the managed bin directory was not first on PATH'
[[ "${readback##*$'\n'}" == "$home/.local/bin/pi" ]] ||
  assertion_failed 'the nvm bin directory shadowed managed Pi'
[[ "$readback" == *$'\n'"$nvm_dir/versions/node/v24.14.1/bin"$'\n'* ]] ||
  assertion_failed 'the default nvm Node bin directory was missing from PATH'

printf 'zshenv-nvm-default-test: ok\n'
