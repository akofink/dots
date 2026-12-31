#!/usr/bin/env bash
# Copy one of these mods into the Herdr app's home, or take it out again. Copies rather than
# links: on WSL the app is a Windows program. Removing operator-attention, nav-history, agent-host or
# resources takes its layout nodes out first, so a layout never names a missing mod. See herdr/README.md.
# Usage: herdr/install-mod.sh <name> [install|add|remove]
# `install` copies the files. `add` (nav-history, operator-attention, agent-host and resources) also places the layout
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
    agent-host) layout_flag=--hosts ;;
    resources) layout_flag=--resources ;;
    *) echo "add is for nav-history, operator-attention, agent-host and resources; use: $0 $name install" >&2; exit 2 ;;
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
    # agent-host runs a copy of the shipped sidebar and peek mods' modules (refresh-mods.py keeps
    # it current).
    if [[ "$name" == agent-host ]]; then
      shipped=$app_home/mods/sheet-side
      peek=$app_home/mods/peek/main.js
      [[ -f "$shipped/agents.js" && -f "$shipped/main.js" && -f "$peek" ]] || {
        [[ "$dest" == "$target" ]] || rmdir -- "$dest"
        echo "agent-host needs the app's sheet-side and peek mods in $app_home/mods; start the app once, then rerun." >&2
        exit 1
      }
      for path in "$shipped"/*.js "$peek"; do
        case $path in
          "$peek") file="shipped-peek.js" ;;
          */main.js) file="shipped.js" ;;
          *) file=${path##*/} ;;
        esac
        cmp -s "$path" "$dest/$file" || { cp "$path" "$dest/$file"; changed=1; }
      done
    fi
    # main.js after what it imports, since the app reloads on each save; mod.json last: it is what
    # makes the app offer the mod.
    paths=()
    for path in "$source_dir"/*.js "$source_dir"/*.svg; do
      [[ "$path" == */main.js ]] || paths+=("$path")
    done
    for path in ${paths[@]+"${paths[@]}"} "$source_dir"/main.js "$source_dir"/mod.json; do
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
    if [[ "$name" == resources ]]; then
      # The running button gives the Files and Changes buttons back before its block goes. Only a button
      # that is on screen hears this, so always name the other way too.
      herdr-app "do" resources.restore-panels >/dev/null 2>&1 || true
      echo "If the Files and Changes buttons are not back, choose them in: herdr-app do app.welcome"
      python3 "$herdr_dir/ensure-layout.py" "$app_home" --remove-resources
    elif [[ "$name" == operator-attention ]]; then
      python3 "$herdr_dir/ensure-layout.py" "$app_home" --remove-attention
    elif [[ "$name" == nav-history ]]; then
      python3 "$herdr_dir/ensure-layout.py" "$app_home" --remove-nav
    elif [[ "$name" == agent-host ]]; then
      python3 "$herdr_dir/ensure-layout.py" "$app_home" --remove-hosts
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
