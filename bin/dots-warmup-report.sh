#!/usr/bin/env bash
set -u

state_home=${XDG_STATE_HOME:-"$HOME/.local/state"}
pending="$state_home/dots-setup/pending"
failure="$state_home/dots-warmup/failure"
# This script is run through a symlink in ~/.local/bin, so its helpers are beside the link's target.
self=${BASH_SOURCE[0]}
if [[ -L "$self" ]]; then
  target=$(readlink "$self")
  [[ "$target" == /* ]] || target=$(dirname -- "$self")/$target
  self=$target
fi
here=$(cd -- "$(dirname -- "$self")" && pwd)
action_list_helper=${DOTS_ACTION_LIST_HELPER:-"$here/personal-action-list.py"}
if [[ -f "$action_list_helper" ]]; then
  python3 "$action_list_helper"
fi
python3 "$here/cli-link-check.py" || true
if [[ -s "$pending" ]]; then
  printf 'Dots setup pending interactive modules: %s\n' "$(<"$pending")"
  rm -f "$pending"
fi
if [[ -s "$failure" ]]; then
  printf 'Dots background warmup failed: %s\n' "$(<"$failure")" >&2
  rm -f "$failure"
fi
