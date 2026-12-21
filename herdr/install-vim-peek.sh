#!/usr/bin/env bash
# Copy the vim-peek link mod into the Herdr app's home, or take it out again. Copies rather than
# links: on WSL the app is a Windows program. Layout steps are in herdr/README.md.
# Usage: herdr/install-vim-peek.sh [install|remove]
set -euo pipefail

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/mods/vim-peek" && pwd)

# shellcheck source=herdr/app-home.sh
source "$(dirname -- "${BASH_SOURCE[0]}")/app-home.sh"
app_home=$(herdr_app_home)
[[ -d "$app_home" ]] || {
  echo "No Herdr app home at $app_home; set HERDR_APP_HOME." >&2
  exit 1
}
target=$app_home/mods/vim-peek

case ${1:-install} in
  install)
    mkdir -p "$target"
    changed=0
    # mod.json last: it is what makes the app offer the mod clicks.
    for file in path.js link.js main.js mod.json; do
      cmp -s "$source_dir/$file" "$target/$file" || { cp "$source_dir/$file" "$target/$file"; changed=1; }
    done
    if ((changed)); then echo "Installed vim-peek in $target"; else echo "vim-peek already current in $target"; fi
    ;;
  remove)
    rm -rf -- "$target"
    echo "Removed $target"
    ;;
  *)
    echo "usage: $0 [install|remove]" >&2
    exit 2
    ;;
esac
