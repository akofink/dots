#!/usr/bin/env bash

# The Homebrew cask installs the font in the macOS user profile. Checked 2026-12-31:
# leave non-macOS font installs alone; this provider does not install into their desktop font stores.
[[ "$(uname -s)" == Darwin ]] || exit 0

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=setup/home-guard.sh
source "$here/../setup/home-guard.sh"
dots_home_guard "$(cd -- "$here/.." && pwd)"

if ! command -v brew >/dev/null 2>&1; then
  echo 'Hack Nerd Font requires Homebrew on macOS.' >&2
  exit 1
fi

export HOMEBREW_NO_AUTO_UPDATE=1
brew list --cask font-hack-nerd-font >/dev/null 2>&1 || brew install --cask font-hack-nerd-font
