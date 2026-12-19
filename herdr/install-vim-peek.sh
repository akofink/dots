#!/usr/bin/env bash
# Copy the vim-peek link mod into the Herdr app's home, or take it out again. Copies rather than
# links: on WSL the app is a Windows program. Layout steps are in herdr/README.md.
# Usage: herdr/install-vim-peek.sh [install|remove]
set -euo pipefail

source_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/mods/vim-peek" && pwd)

app_home=${HERDR_APP_HOME:-}
if [[ -z "$app_home" ]]; then
  if command -v wslpath >/dev/null 2>&1; then
    # Windows programs are not always on PATH.
    cmd=$(command -v cmd.exe || echo /mnt/c/Windows/System32/cmd.exe)
    windows_home=$(cd /mnt/c && "$cmd" /d /c 'echo %USERPROFILE%' | tr -d '\r')
    app_home=$(wslpath -u "$windows_home")/.config/herdr-app
  else
    app_home=$HOME/.config/herdr-app
  fi
fi
[[ -d "$app_home" ]] || {
  echo "No Herdr app home at $app_home; set HERDR_APP_HOME." >&2
  exit 1
}
target=$app_home/mods/vim-peek

case ${1:-install} in
  install)
    mkdir -p "$target"
    # mod.json last: it is what makes the app offer the mod clicks.
    for file in path.js link.js main.js mod.json; do
      cp "$source_dir/$file" "$target/$file"
    done
    echo "Installed vim-peek in $target"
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
