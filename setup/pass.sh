#!/usr/bin/env bash

guard_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
# shellcheck source=setup/home-guard.sh
source "$guard_dir/home-guard.sh"
dots_home_guard "$(cd -- "$guard_dir/.." && pwd)"

export PASS_GPG_KEY=${PASS_GPG_KEY:-"A412F50"}

# The store `pass` itself acts on: the reset below must never reach one that already exists.
if [ ! -d "${PASSWORD_STORE_DIR:-$HOME/.password-store}" ]; then
  pass init $PASS_GPG_KEY
  pass git init
  pass git remote add origin https://github.com/akofink/pass.git
  pass git fetch origin
  pass git reset --hard origin/main
fi
