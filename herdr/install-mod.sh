#!/usr/bin/env bash
# Copy one of these mods into the Herdr app's home, or take it out again. Copies rather than
# links: on WSL the app is a Windows program. Removing operator-attention or nav-history takes its
# layout nodes out first, so a layout never names a missing mod. See herdr/README.md.
# Usage: herdr/install-mod.sh <name> [install|remove]
set -euo pipefail

name=${1:-}
herdr_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
if [[ -z "$name" || "$name" == */* || ! -d "$herdr_dir/mods/$name" ]]; then
  echo "usage: $0 <name> [install|remove]" >&2
  exit 2
fi
source_dir=$herdr_dir/mods/$name

# shellcheck source=herdr/app-home.sh
source "$herdr_dir/app-home.sh"
app_home=$(herdr_app_home)
[[ -d "$app_home" ]] || {
  echo "No Herdr app home at $app_home; set HERDR_APP_HOME." >&2
  exit 1
}
target=$app_home/mods/$name

case ${2:-install} in
  install)
    mkdir -p "$target"
    changed=0
    # mod.json last: it is what makes the app offer the mod.
    for path in "$source_dir"/*.js "$source_dir"/*.svg "$source_dir"/mod.json; do
      [[ -e "$path" ]] || continue
      file=${path##*/}
      cmp -s "$path" "$target/$file" || { cp "$path" "$target/$file"; changed=1; }
    done
    if ((changed)); then echo "Installed $name in $target"; else echo "$name already current in $target"; fi
    ;;
  remove)
    if [[ "$name" == operator-attention ]]; then
      python3 "$herdr_dir/ensure-layout.py" "$app_home" --remove-attention
    elif [[ "$name" == nav-history ]]; then
      python3 "$herdr_dir/ensure-layout.py" "$app_home" --remove-nav
    fi
    rm -rf -- "$target"
    echo "Removed $target"
    ;;
  *)
    echo "usage: $0 <name> [install|remove]" >&2
    exit 2
    ;;
esac
