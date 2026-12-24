#!/usr/bin/env bash
# Copy one of these mods into the Herdr app's home, or take it out again. Copies rather than
# links: on WSL the app is a Windows program. Removing operator-attention or nav-history takes its
# layout nodes out first, so a layout never names a missing mod. See herdr/README.md.
# Usage: herdr/install-mod.sh <name> [install|add|remove]
# `install` copies the files. `add` (nav-history and operator-attention) also places the layout
# blocks, after saving a copy of the layout. `remove` is remembered, so `syncdots` stops naming it.
set -euo pipefail

name=${1:-}
herdr_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
if [[ -z "$name" || "$name" == */* || ! -d "$herdr_dir/mods/$name" ]]; then
  echo "usage: $0 <name> [install|add|remove]" >&2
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
# Written by `remove`, read by refresh-mods.py.
removed=$app_home/.removed-$name
# Written by an `add` that could not place its blocks, so `syncdots` keeps naming the mod.
unplaced=$app_home/.unplaced-$name

action=${2:-install}
layout_flag=''
if [[ "$action" == add ]]; then
  case $name in
    nav-history) layout_flag=--nav ;;
    operator-attention) layout_flag=--attention ;;
    *) echo "add is for nav-history and operator-attention; use: $0 $name install" >&2; exit 2 ;;
  esac
fi

case $action in
  install|add)
    # A new mod arrives whole, in one rename: the app docks a folder it first sees without its
    # mod.json into the shown layout.
    dest=$target
    [[ -e "$target" ]] || dest=$app_home/.installing-$name
    mkdir -p "$app_home/mods" "$dest"
    changed=0
    # mod.json last: it is what makes the app offer the mod.
    for path in "$source_dir"/*.js "$source_dir"/*.svg "$source_dir"/mod.json; do
      [[ -e "$path" ]] || continue
      file=${path##*/}
      cmp -s "$path" "$dest/$file" || { cp "$path" "$dest/$file"; changed=1; }
    done
    [[ "$dest" == "$target" ]] || { mv -- "$dest" "$target"; changed=1; }
    if ((changed)); then echo "Installed $name in $target"; else echo "$name already current in $target"; fi
    # A plain install is setup, which places the blocks itself; a failed `add` records it again below.
    rm -f -- "$removed" "$unplaced"
    if [[ -n "$layout_flag" ]]; then
      backups=${XDG_STATE_HOME:-$HOME/.local/state}/dots-herdr/layout-backups
      python3 "$herdr_dir/ensure-layout.py" "$app_home" "$layout_flag" --backup "$backups" || {
        : > "$unplaced"
        echo "$name is installed but its blocks are not all in the layout; fix the above and rerun: $0 $name add" >&2
        exit 1
      }
      rm -f -- "$unplaced"
      echo "To undo: $herdr_dir/install-mod.sh $name remove"
      [[ "$name" != operator-attention ]] ||
        echo "The chat question hook is not part of this; ./setup.sh --only herdr installs it."
    fi
    ;;
  remove)
    if [[ "$name" == operator-attention ]]; then
      python3 "$herdr_dir/ensure-layout.py" "$app_home" --remove-attention
    elif [[ "$name" == nav-history ]]; then
      python3 "$herdr_dir/ensure-layout.py" "$app_home" --remove-nav
    fi
    rm -rf -- "$target"
    : > "$removed"
    rm -f -- "$unplaced"
    echo "Removed $target"
    ;;
  *)
    echo "usage: $0 <name> [install|add|remove]" >&2
    exit 2
    ;;
esac
