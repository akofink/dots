#!/usr/bin/env bash

# shellcheck source-path=SCRIPTDIR

if ! declare -F err >/dev/null 2>&1; then
  err() { echo "$@" 1>&2; }
fi

if ! declare -F fatal >/dev/null 2>&1; then
  fatal() { err "$@" 1>&2; exit 1; }
fi

if ! declare -F warn >/dev/null 2>&1; then
  warn() { err "$@"; }
fi

if [[ -z "${DOTS_REPO:-}" ]]; then
  util_script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
  DOTS_REPO=$(cd -- "$util_script_dir/.." && pwd)
  export DOTS_REPO
fi

# Before the early return: an inherited UTIL_SETUP_COMPLETE must not skip this. bootstrap.sh
# embeds this file and guards from its env.sh part instead.
if [[ "$(basename -- "${BASH_SOURCE[0]:-bootstrap.sh}")" == util.sh ]]; then
  util_guard_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
  # shellcheck source=setup/home-guard.sh
  source "$util_guard_dir/home-guard.sh"
  dots_home_guard "$(cd -- "$util_guard_dir/.." && pwd)" "$DOTS_REPO"
fi

if [[ -n "${UTIL_SETUP_COMPLETE:-}" ]]; then
  return
fi

is_truthy() {
  case "${1:-}" in
    1|true|TRUE|yes|YES|on|ON)
      return 0
      ;;
    *)
      return 1
      ;;
  esac
}

if [[ -z "${ENV_SETUP_COMPLETE:-}" ]]; then
  script_dir=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)
  if [[ -z "$script_dir" ]]; then
    fatal "Unable to determine util.sh directory"
  fi

  if ! pushd "$script_dir" > /dev/null; then
    fatal "Failed to enter $script_dir"
  fi

  # shellcheck source=setup/env.sh
  source env.sh

  if ! popd > /dev/null; then
    fatal "Failed to return from $script_dir"
  fi
fi

DOTS_BACKUP_DIR=${DOTS_BACKUP_DIR:-$DOTS_REPO/.backups}
export DOTS_BACKUP_DIR

backup_path_prefix() {
  local destination="$1"
  printf '%s/%s' "$DOTS_BACKUP_DIR" "${destination#/}"
}

# Returns 0 when an archived copy of the destination already has the same contents.
destination_has_matching_backup() {
  local destination="$1"
  local backup
  local backup_prefix
  # A link is preserved only by moving it aside, and a backed-up link preserves no contents.
  [[ -L "$destination" ]] && return 1
  backup_prefix=$(backup_path_prefix "$destination") || fatal "Failed to determine backup path for $destination"
  for backup in "$backup_prefix".old.*; do
    [[ -e "$backup" && ! -L "$backup" ]] || continue
    if cmp -s "$destination" "$backup"; then
      return 0
    fi
  done
  return 1
}

# Creates a timestamped backup when no existing archive matches current contents.
backup_destination_if_needed() {
  local destination="$1"

  if destination_has_matching_backup "$destination"; then
    return
  fi

  move_to_backup "$destination"
}

# Moves a path into the backups. Never replaces one: a taken name moves to the next stamp, which stays
# in the 12-digit form dots-backups.sh recognizes.
move_to_backup() {
  local destination="$1"
  local timestamp prefix backup
  timestamp=$(date +%y%m%d%H%M%S) || fatal "Failed to generate backup timestamp"
  prefix=$(backup_path_prefix "$destination") || fatal "Failed to determine backup path for $destination"
  backup="$prefix.old.$timestamp"
  while [[ -e "$backup" || -L "$backup" ]]; do
    timestamp=$((10#$timestamp + 1))
    backup="$prefix.old.$timestamp"
  done
  # Checked here: callers run with errexit off, and a rewrite must never follow a failed backup.
  mkdir -p "$(dirname -- "$backup")" && mv "$destination" "$backup" || fatal "Failed to back up $destination"
}

install_symlink() {
  local source="$1"
  local destination="$2"

  if [[ -z "$source" || -z "$destination" ]]; then
    return
  fi

  if [[ ! -e "$source" ]]; then
    fatal "Cannot symlink missing source: $source"
  fi

  local destination_dir
  destination_dir=$(dirname -- "$destination") || fatal "Failed to determine directory for $destination"
  mkdir -p "$destination_dir"

  if [[ -L "$destination" ]]; then
    local current_target
    current_target=$(readlink "$destination") || fatal "Failed to read symlink $destination"
    if [[ "$current_target" == "$source" ]]; then
      return
    fi
  fi

  if [[ -e "$destination" || -L "$destination" ]]; then
    move_to_backup "$destination"
  fi

  ln -s "$source" "$destination"
}

remove_symlink_if_points_to() {
  local destination="$1"
  local source_prefix="$2"

  if [[ ! -L "$destination" ]]; then
    return
  fi

  local current_target
  current_target=$(readlink "$destination") || fatal "Failed to read symlink $destination"
  if [[ "$current_target" == "$source_prefix" || "$current_target" == "$source_prefix"/* ]]; then
    rm -f "$destination"
  fi
}

# eval_template templates/.vimrc.template ~/.vimrc
# eval_template templates/.zshrc ~/.zshrc '$GIT_EMAIL $GIT_SIGNINGKEY'
#
# Safely applies envsubst to a template file and installs it at the destination.
# Archives existing destination files in place by appending a timestamp.
#
# 1: template file
# 2: destination file
# 3: (optional) shell-format string of variables to substitute, e.g. '$FOO $BAR'.
#    When provided, only the listed variables are expanded; all other $VAR
#    references are passed through verbatim, which is essential for templates
#    (such as .zshrc) that contain runtime shell variables alongside the
#    setup-time variables being substituted.
#    When omitted, envsubst expands every $VAR in the template.
eval_template() {
  local template="$1"
  local destination="$2"
  local subst_vars="${3:-}"
  local has_subst_vars=0
  if [[ $# -ge 3 ]]; then
    has_subst_vars=1
  fi

  if [[ -z "$destination" ]]; then
    return
  fi

  if ! command -v envsubst &> /dev/null; then
    fatal "No envsubst command found!"
  fi

  local rendered
  rendered=$(mktemp) || fatal "Failed to create temp file for rendering $template"
  # Render the template once so we can compare before overwriting.
  # Pass $subst_vars whenever the caller provides the third argument. An empty
  # string intentionally tells envsubst to substitute nothing at all.
  if [[ $has_subst_vars -eq 1 ]]; then
    if ! envsubst "$subst_vars" < "$template" > "$rendered"; then
      rm -f "$rendered"
      fatal "Failed to render template $template"
    fi
  else
    if ! envsubst < "$template" > "$rendered"; then
      rm -f "$rendered"
      fatal "Failed to render template $template"
    fi
  fi

  if [[ -f "$destination" || -L "$destination" ]]; then
    # Nothing to do when the destination already matches the rendered template.
    if cmp -s "$rendered" "$destination"; then
      rm -f "$rendered"
      return
    fi

    # Only archive the current file when its contents are not already preserved.
    backup_destination_if_needed "$destination"
  fi

  if ! cat "$rendered" > "$destination"; then
    rm -f "$rendered"
    fatal "Failed to write rendered template to $destination"
  fi
  rm -f "$rendered"
}

export UTIL_SETUP_COMPLETE=1
