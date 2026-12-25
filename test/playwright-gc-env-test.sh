#!/usr/bin/env bash
# Shell setup exports PLAYWRIGHT_SKIP_BROWSER_GC=1 for zsh, bash and dots' own setup scripts.

set -euo pipefail

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
tmpdir=$(mktemp -d)
trap 'rm -rf "$tmpdir"' EXIT

home="$tmpdir/home"
stubs="$tmpdir/stubs"
mkdir -p "$home/.oh-my-zsh/custom/plugins/zsh-autosuggestions" "$stubs"
touch "$home/.oh-my-zsh/oh-my-zsh.sh"
printf '# distribution file\n' >"$home/.bashrc"
printf '#!/bin/sh\nexit 0\n' >"$stubs/zsh"
printf '#!/bin/sh\necho "tester:x:1000:1000::/home/tester:%s"\n' "$stubs/zsh" >"$stubs/getent"
for command in chsh curl git sudo; do printf '#!/bin/sh\nexit 1\n' >"$stubs/$command"; done
chmod +x "$stubs"/*

for _ in 1 2; do
  # shellcheck disable=SC2016
  env -i HOME="$home" PATH="$stubs:$PATH" USER=tester DOTS_REPO="$repo_root" REPOS_SETUP_COMPLETE=1 PLATFORM=Linux \
    bash -c 'set -e; SUDO=(); ZSH_BUILD_DEPS=()
      eval_template() { :; }; install_symlink() { :; }
      source "$DOTS_REPO/setup/zsh.sh"'
done

# shellcheck disable=SC2016
show='printf %s "${PLAYWRIGHT_SKIP_BROWSER_GC:-unset}"'
for file in .bashrc .profile; do
  [[ "$(grep -cx 'export PLAYWRIGHT_SKIP_BROWSER_GC=1' "$home/$file")" == 1 ]] ||
    assertion_failed "$file did not get the export exactly once"
  [[ "$(env -i HOME="$home" bash --norc --noprofile -c ". \"\$HOME/$file\"; $show")" == 1 ]] ||
    assertion_failed "bash did not export the variable from $file"
done
grep -qx '# distribution file' "$home/.bashrc" || assertion_failed '.bashrc lost its content'

[[ "$(env -i HOME="$home" DOTS_SETUP_ENV_ONLY=1 bash -c "source \"$repo_root/setup/env.sh\" >/dev/null; $show")" == 1 ]] ||
  assertion_failed 'setup scripts did not export the variable'

if zsh_bin=$(command -v zsh); then
  [[ "$(env -i HOME="$home" PATH=/usr/bin:/bin "$zsh_bin" -dfc "source \"$repo_root/templates/.zshenv\"; $show")" == 1 ]] ||
    assertion_failed '.zshenv did not export the variable'
fi

printf 'playwright-gc-env-test: ok\n'
