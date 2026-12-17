#!/usr/bin/env bash

# Setup writes to HOME and the machine from whatever checkout it runs in. With the account's own
# HOME it runs only from the canonical clones, the same rule dots-sync.sh applies to link setup and
# warmup, so a fixture or task worktree that inherited HOME stops before its first write. A
# throwaway HOME is unaffected. DOTS_REAL_HOME is for tests.
#
# dots_home_guard <dots checkout>...: exit unless every given checkout may set up this HOME.
dots_home_guard() {
  local user real_home=${DOTS_REAL_HOME:-} path canonical
  if [[ -z "$real_home" ]]; then
    user=$(id -un)
    [[ "$user" =~ ^[A-Za-z0-9._-]+$ ]] && eval "real_home=~$user"
    [[ -d "$real_home" ]] || real_home=$HOME
  fi
  [[ "$HOME" -ef "$real_home" ]] || return 0
  canonical="$real_home/dev/repos"
  # String equality covers a first bootstrap, before the clone exists; -ef covers cloud links.
  for path in "$@"; do
    if [[ "$path" != "$canonical/dots" && ! "$path" -ef "$canonical/dots" ]]; then
      printf 'Refusing to run dots setup: %s is not %s and HOME is the real home. Run it from that clone, or set HOME to a throwaway directory.\n' "$path" "$canonical/dots" >&2
      exit 1
    fi
  done
  path=${NOTES_REPO:-}
  if [[ -n "$path" && "$path" != "$canonical/notes" && ! "$path" -ef "$canonical/notes" && ! "$path" -ef "$canonical/notes-agent" ]]; then
    printf 'Refusing to run dots setup: NOTES_REPO=%s is not %s and HOME is the real home. Run it with the canonical clone, or set HOME to a throwaway directory.\n' "$path" "$canonical/notes" >&2
    exit 1
  fi
}
