#!/usr/bin/env bash

quiet=0
verbose=0
warmup_child=0
no_prune=0
for arg in "$@"; do
case "$arg" in
-h|--help)
  cat <<'EOF'
Usage: syncdots [--quiet] [--verbose] [--no-prune] [--warmup-child] [-h | --help]

Syncs the dots and notes repositories: pulls both, then pushes. A pull
fast-forwards; only a branch that diverged from its upstream is rebased,
with its merge commits kept. A rebase that conflicts is aborted, leaving
the branch where it was, and its conflicting paths are listed for you to
integrate by hand. Running it is a side-effecting sync; --help only prints
this text.

  --quiet         Suppress progress messages.
  --verbose       Show Git and link-setup output; otherwise only on failure.
  --no-prune      Preserve all notes task worktrees, branches, and ignored evidence;
                  skip managed pruning and the session scratch sweep for this invocation only.
  NOTES_TASK_ENABLE_PRUNE=0 turns both off.

  With --quiet or no terminal on stdin, credential prompts are disabled and each
  network Git command is stopped after DOTS_SYNC_GIT_TIMEOUT seconds (120).

  --warmup-child  Internal: run the post-sync warmup child.
  -h, --help      Print this usage and exit without syncing.

Progress goes to stderr. A result with per-phase timings goes to stdout.
EOF
  exit 0
  ;;
--quiet) quiet=1 ;;
--verbose) verbose=1 ;;
--no-prune) no_prune=1 ;;
--warmup-child) quiet=1; warmup_child=1 ;;
*) printf 'Unknown syncdots argument: %s\n' "$arg" >&2; exit 2 ;;
esac
done

dots_repo=${DOTS_REPO:-"${DEV_REPOS:-"$HOME/dev/repos"}/dots"}
notes_repo=${NOTES_REPO:-"${DEV_REPOS:-"$HOME/dev/repos"}/notes"}
notes_only=${DOTS_SYNC_NOTES_ONLY:-0}
state_dir=${XDG_STATE_HOME:-"$HOME/.local/state"}/dots-sync
# Link setup, warmup setup and updates write to HOME and the machine, from whatever the repo paths
# hold. With the account's own HOME they run only from the canonical clones: a sync of fixture repos
# that inherited HOME does its Git work only. A throwaway HOME is unaffected. DOTS_REAL_HOME is for tests.
home_guard() {
  local user real_home=${DOTS_REAL_HOME:-} name path
  if [[ -z "$real_home" ]]; then
    user=$(id -un)
    [[ "$user" =~ ^[A-Za-z0-9._-]+$ ]] && eval "real_home=~$user"
    [[ -d "$real_home" ]] || real_home=$HOME
  fi
  [[ "$HOME" -ef "$real_home" ]] || return 0
  local -a checks=("DOTS_REPO|$dots_repo|$real_home/dev/repos/dots")
  # notes-task publish runs a notes-only sync of whichever clone owns the task.
  if [[ "$notes_only" == 1 && "$notes_repo" -ef "$real_home/dev/repos/notes-agent" ]]; then
    :
  else
    checks+=("NOTES_REPO|$notes_repo|$real_home/dev/repos/notes")
  fi
  [[ -z "${NOTES_AGENT_REPO:-}" ]] || checks+=("NOTES_AGENT_REPO|$NOTES_AGENT_REPO|$real_home/dev/repos/notes-agent")
  [[ -z "${NOTES_WORKTREE_ROOT:-}" ]] || checks+=("NOTES_WORKTREE_ROOT|$NOTES_WORKTREE_ROOT|$real_home/dev/worktrees/notes")
  local check
  for check in "${checks[@]}"; do
    IFS='|' read -r name path real_home <<< "$check"
    if [[ "$path" != "$real_home" && ! "$path" -ef "$real_home" ]]; then
      printf 'Skipping link setup, warmup and updates: %s=%s is not %s and HOME is the real home\n' "$name" "$path" "$real_home" >&2
      return 1
    fi
  done
}
home_allowed=1
home_guard || home_allowed=0

# The sync lock covers Git and link writes; the warmup lock serializes warmups.
# lock_dir and lock_label select which one the lock functions act on.
sync_lock_dir="$state_dir/lock"
warmup_lock_dir="$state_dir/warmup-lock"
lock_dir=$sync_lock_dir
lock_label=sync
lock_wait_seconds=${DOTS_SYNC_LOCK_WAIT:-180}
warmup_lock_wait_seconds=${DOTS_WARMUP_LOCK_WAIT:-900}
lock_max_delay_seconds=5
lock_report_interval_seconds=30
lock_ownerless_grace_seconds=30
# Each vanished lock needs another process to take and drop it within one mkdir, so a failure
# that repeats this often in a row is mkdir's own.
lock_vanish_retries=3
lock_hostname=$(hostname)
if [[ ! "$lock_wait_seconds" =~ ^[0-9]+$ || ! "$warmup_lock_wait_seconds" =~ ^[0-9]+$ ]]; then
  printf 'DOTS_SYNC_LOCK_WAIT and DOTS_WARMUP_LOCK_WAIT must be whole numbers of seconds\n' >&2
  exit 2
fi

# An unattended sync cannot answer a credential prompt, and a hung helper would
# hold the sync lock indefinitely: forbid prompts and bound each network command.
net_timeout=()
unset DOTS_SYNC_NET_TIMEOUT
if [[ $quiet -eq 1 || ! -t 0 ]]; then
  export GIT_TERMINAL_PROMPT=0 GCM_INTERACTIVE=never
  # Windows Git Credential Manager, called from WSL, only sees listed variables.
  export WSLENV="${WSLENV:+$WSLENV:}GCM_INTERACTIVE"
  timeout_bin=$(command -v timeout || command -v gtimeout)
  if [[ -n "$timeout_bin" ]]; then
    export DOTS_SYNC_NET_TIMEOUT=${DOTS_SYNC_GIT_TIMEOUT:-120}
    net_timeout=("$timeout_bin" --kill-after=10 "$DOTS_SYNC_NET_TIMEOUT")
  fi
fi

if ! mkdir -p "$state_dir"; then
  printf 'Unable to create dots sync state directory: %s\n' "$state_dir" >&2
  exit 1
fi

process_start_time() {
  ps -p "$1" -o lstart= 2>/dev/null | awk '{$1 = $1; print}'
}

path_identity() {
  if [[ $(uname -s) == Darwin ]]; then
    stat -f '%d:%i' "$1" 2>/dev/null
  else
    stat -c '%d:%i' "$1" 2>/dev/null
  fi
}

path_is_older_than_grace() {
  local path=$1 path_mtime now
  if [[ $(uname -s) == Darwin ]]; then
    path_mtime=$(stat -f %m "$path" 2>/dev/null) || return 1
  else
    path_mtime=$(stat -c %Y "$path" 2>/dev/null) || return 1
  fi
  now=$(date +%s) || return 1
  [[ "$path_mtime" =~ ^[0-9]+$ && "$now" =~ ^[0-9]+$ ]] || return 1
  (( now - path_mtime >= lock_ownerless_grace_seconds ))
}

lock_is_stale() {
  local owner_pid owner_host owner_start current_start

  if [[ -d "$lock_dir/reclaim" ]] && ! path_is_older_than_grace "$lock_dir/reclaim"; then
    return 1
  fi
  if [[ -r "$lock_dir/owner" ]]; then
    IFS=$'\t' read -r owner_pid owner_host owner_start < "$lock_dir/owner" || :
    [[ "$owner_pid" =~ ^[0-9]+$ && -n "$owner_host" && -n "$owner_start" ]] || return 1
    # A lock from another host cannot be validated safely; leave it alone.
    [[ "$owner_host" == "$lock_hostname" ]] || return 1
    if kill -0 "$owner_pid" 2>/dev/null; then
      current_start=$(process_start_time "$owner_pid")
      [[ -n "$current_start" ]] || return 1
      [[ "$current_start" == "$owner_start" ]] && return 1
    fi
    return 0
  fi

  path_is_older_than_grace "$lock_dir"
}

write_lock_owner() {
  local start_time owner_tmp
  start_time=$(process_start_time "$$")
  [[ -n "$start_time" ]] || return 1
  owner_tmp="$lock_dir/owner.tmp.$$"
  if ! printf '%s\t%s\t%s\n' "$$" "$lock_hostname" "$start_time" > "$owner_tmp"; then
    return 1
  fi
  mv "$owner_tmp" "$lock_dir/owner"
}

now_ms() {
  if [[ -n "${EPOCHREALTIME:-}" ]]; then
    local micros=${EPOCHREALTIME/[.,]/}
    printf '%s\n' "$(( micros / 1000 ))"
  else
    printf '%s000\n' "$(date +%s)"
  fi
}

seconds_since() {
  local elapsed=$(( $(now_ms) - $1 ))
  printf '%d.%d' "$(( elapsed / 1000 ))" "$(( elapsed % 1000 / 100 ))"
}

# The holder's current phase and when it took the lock, for waiters to report.
set_phase() {
  local phase=$1 since=${2:-$lock_since} status_tmp="$lock_dir/status.tmp.$$"
  if printf '%s\t%s\n' "$phase" "$since" > "$status_tmp" 2>/dev/null; then
    mv -f "$status_tmp" "$lock_dir/status" 2>/dev/null || rm -f "$status_tmp"
  fi
}

describe_holder() {
  local rest since='' mtime_flag=-c mtime_format=%Y
  holder_pid='' holder_phase='' holder_age=unknown
  [[ -r "$lock_dir/owner" ]] && IFS=$'\t' read -r holder_pid rest 2>/dev/null < "$lock_dir/owner"
  [[ -r "$lock_dir/status" ]] && IFS=$'\t' read -r holder_phase since 2>/dev/null < "$lock_dir/status"
  if [[ ! "$since" =~ ^[0-9]+$ ]]; then
    [[ $(uname -s) == Darwin ]] && { mtime_flag=-f; mtime_format=%m; }
    since=$(stat "$mtime_flag" "$mtime_format" "$lock_dir" 2>/dev/null)
  fi
  [[ "$since" =~ ^[0-9]+$ ]] && holder_age=$(( $(date +%s) - since ))
  holder_pid=${holder_pid:-unknown}
  holder_phase=${holder_phase:-unknown}
}

lock_owned_by_me() {
  local owner_pid owner_host owner_start
  [[ -r "$lock_dir/owner" ]] || return 1
  IFS=$'\t' read -r owner_pid owner_host owner_start 2>/dev/null < "$lock_dir/owner" || :
  [[ "$owner_pid" == "$$" && "$owner_host" == "$lock_hostname" && "$owner_start" == "$(process_start_time "$$")" ]]
}

acquire_lock() {
  local started=$SECONDS waited delay=1 pause reported='' next_report=0 stale_lock observed_identity reclaim_identity reclaim_claim
  local mkdir_error vanished=0

  while ! mkdir_error=$(mkdir "$lock_dir" 2>&1); do
    if [[ ! -d "$lock_dir" ]]; then
      # The holder can release the lock, or a reclaimer move it, between the failed mkdir and
      # this check, so try again at once. A mkdir that keeps failing without a lock directory
      # appearing is a real failure: a file in the way, permissions or a missing parent.
      if (( vanished < lock_vanish_retries )); then
        vanished=$(( vanished + 1 ))
        continue
      fi
      printf 'Unable to acquire dots %s lock: %s\n' "$lock_label" "$lock_dir" >&2
      [[ -z "$mkdir_error" ]] || printf '%s\n' "$mkdir_error" >&2
      return 1
    fi
    vanished=0

    # A sync from before the separate warmup lock hands its lock to the child.
    lock_owned_by_me && break

    observed_identity=$(path_identity "$lock_dir")
    if [[ -n "$observed_identity" ]] && lock_is_stale; then
      if [[ -d "$lock_dir/reclaim" ]]; then
        # An old marker is abandoned. The nested claim refreshes its age
        # atomically so only one contender can recover this marker at a time.
        reclaim_identity=$(path_identity "$lock_dir/reclaim")
        reclaim_claim="$lock_dir/reclaim/recovering"
        if [[ -n "$reclaim_identity" ]] && mkdir "$reclaim_claim" 2>/dev/null; then
          if [[ $(path_identity "$lock_dir") == "$observed_identity" && $(path_identity "$lock_dir/reclaim") == "$reclaim_identity" ]]; then
            stale_lock="$state_dir/lock.stale.$$.${RANDOM}.$(date +%s)"
            if mv "$lock_dir" "$stale_lock" 2>/dev/null; then
              rm -rf "$stale_lock"
              printf 'Reclaimed stale dots %s lock: %s\n' "$lock_label" "$lock_dir" >&2
              continue
            fi
          else
            rmdir "$reclaim_claim" 2>/dev/null || :
          fi
        fi
      elif mkdir "$lock_dir/reclaim" 2>/dev/null; then
        # The in-lock marker serializes reclaimers. Check the directory identity
        # again so a contender cannot move a replacement lock it did not inspect.
        if [[ $(path_identity "$lock_dir") == "$observed_identity" ]]; then
          stale_lock="$state_dir/lock.stale.$$.${RANDOM}.$(date +%s)"
          if mv "$lock_dir" "$stale_lock" 2>/dev/null; then
            rm -rf "$stale_lock"
            printf 'Reclaimed stale dots %s lock: %s\n' "$lock_label" "$lock_dir" >&2
            continue
          else
            rmdir "$lock_dir/reclaim" 2>/dev/null || :
          fi
        else
          rmdir "$lock_dir/reclaim" 2>/dev/null || :
        fi
      fi
    fi

    waited=$(( SECONDS - started ))
    describe_holder
    if (( waited >= lock_wait_seconds )); then
      printf 'error: dots %s lock held\nlock:\n  holder_pid: %s\n  phase: %s\n  age_s: %s\n  waited_s: %s\n' \
        "$lock_label" "$holder_pid" "$holder_phase" "$holder_age" "$waited"
      printf 'help: rerun `syncdots` after the holder finishes, or set DOTS_SYNC_LOCK_WAIT=<seconds> to wait longer\n'
      return 1
    fi

    # Report on the first wait, when the holder or its phase changes, and periodically.
    if [[ "$reported" != "$holder_pid/$holder_phase" ]] || (( waited >= next_report )); then
      printf 'dots %s lock held by pid %s (phase %s, age %ss); waited %ss of %ss\n' \
        "$lock_label" "$holder_pid" "$holder_phase" "$holder_age" "$waited" "$lock_wait_seconds" >&2
      reported="$holder_pid/$holder_phase"
      next_report=$(( waited + lock_report_interval_seconds ))
    fi
    pause=$delay
    (( pause > lock_wait_seconds - waited )) && pause=$(( lock_wait_seconds - waited ))
    delay=$(( delay * 2 ))
    (( delay > lock_max_delay_seconds )) && delay=$lock_max_delay_seconds
    if ! sleep "$pause"; then
      printf 'Interrupted while waiting for dots %s lock: %s\n' "$lock_label" "$lock_dir" >&2
      return 1
    fi
  done

  if ! write_lock_owner; then
    printf 'Unable to record dots %s lock owner: %s\n' "$lock_label" "$lock_dir" >&2
    rmdir "$lock_dir" 2>/dev/null || :
    return 1
  fi
  lock_since=$(date +%s)
  set_phase start
}

use_sync_lock() { lock_dir=$sync_lock_dir; lock_label=sync; }
use_warmup_lock() { lock_dir=$warmup_lock_dir; lock_label=warmup; }
# Releases the selected lock only if this process owns it.
release_lock() {
  if lock_owned_by_me; then
    rm -f "$lock_dir/status" "$lock_dir/owner"
    rmdir "$lock_dir" 2>/dev/null || :
  fi
}
# Invoked indirectly by the EXIT trap.
# shellcheck disable=SC2329
cleanup_locks() {
  rm -f "$state_dir/output.$$"
  use_sync_lock
  release_lock
  use_warmup_lock
  release_lock
}
trap cleanup_locks EXIT

# Setup reads both checkouts and writes links, so it holds the sync lock. The
# long updates hold only the warmup lock and never block a sync.
if [[ "$warmup_child" -eq 1 ]]; then
  [[ "$home_allowed" -eq 1 ]] || exit 0
  warmup_status=0
  sync_wait_seconds=$lock_wait_seconds
  use_warmup_lock
  lock_wait_seconds=$warmup_lock_wait_seconds
  acquire_lock || exit 1
  warmup_since=$lock_since
  set_phase setup
  use_sync_lock
  lock_wait_seconds=$sync_wait_seconds
  if acquire_lock; then
    set_phase warmup_setup
    DOTS_WARMUP_LOCKED=1 "$dots_repo/bin/dots-warmup.sh" setup || warmup_status=1
    release_lock
  else
    warmup_status=1
    warmup_state="${XDG_STATE_HOME:-"$HOME/.local/state"}/dots-warmup"
    mkdir -p "$warmup_state" && printf 'Warmup setup skipped: sync lock unavailable\n' > "$warmup_state/failure"
  fi
  use_warmup_lock
  set_phase update "$warmup_since"
  DOTS_WARMUP_LOCKED=1 "$dots_repo/bin/dots-warmup.sh" update || warmup_status=1
  exit "$warmup_status"
fi

# Starts a command that outlives this sync, appending its output to the first argument. `hc exec` ends
# the process group it started and, on Linux, any process still carrying HC_SCOPE. The inner bash is
# started without HC_SCOPE so that no child ever shows it, and `set -m` gives the job its own group.
detach() {
  env -u HC_SCOPE bash -c 'set -m; log=$1; shift; nohup "$@" >> "$log" 2>&1 </dev/null &' detach "$@"
}

sync_started=$(now_ms)
if ! acquire_lock; then
  exit 1
fi
phase_rows=("lock_wait,ok,$(seconds_since "$sync_started")")

if [[ $quiet -eq 1 ]]; then
  if ! date +%s > "$state_dir/last-attempt"; then
    printf 'Unable to record dots sync attempt: %s\n' "$state_dir/last-attempt" >&2
    exit 1
  fi
fi

failed_phases=()

# phase_begin also tells waiters what the lock holder is doing.
phase_begin() {
  phase_name=$1
  set_phase "$phase_name"
  phase_started=$(now_ms)
}

phase_end() {
  phase_rows+=("$phase_name,$1,$(seconds_since "$phase_started")")
  [[ $1 != failed ]] || failed_phases+=("$phase_name")
}

progress() {
  [[ $quiet -eq 1 ]] || printf '%s\n' "$*" >&2
}

# Runs a command, showing its output only on failure or with --verbose.
run_captured() {
  if [[ $verbose -eq 1 ]]; then
    "$@" >&2
    return $?
  fi
  local output="$state_dir/output.$$" status
  "$@" > "$output" 2>&1
  status=$?
  (( status == 0 )) || cat "$output" >&2
  rm -f "$output"
  return "$status"
}

# Like run_captured, but the command's standard output is this function's, for the caller to read.
read_captured() {
  if [[ $verbose -eq 1 ]]; then
    "$@"
    return $?
  fi
  local output="$state_dir/output.$$" status
  "$@" 2> "$output"
  status=$?
  (( status == 0 )) || cat "$output" >&2
  rm -f "$output"
  return "$status"
}

# notes-task open, publish and prune fetch in the notes clones, and publish fast-forwards main.
# Git keeps one FETCH_HEAD and one origin/main per clone, so either one during a notes pull fails
# the pull. The notes pull and push therefore hold the lock notes-task takes for those, through the
# notes-task beside this script (a DOTS_REPO copy may predate with-fetch-lock). So does the check
# for tracked edits that chooses between the pull and the dirty-checkout sync: publish's fast-forward
# writes the index before it moves main, so outside the lock its half-done fast-forward reads as
# staged changes. Without python3 notes-task cannot run, so there is nothing to wait for.
notes_fetch_lock=()
if command -v python3 >/dev/null 2>&1; then
  notes_task_tool=$(python3 -c 'import os, sys; print(os.path.join(os.path.dirname(os.path.realpath(sys.argv[1])), "notes-task.py"))' "${BASH_SOURCE[0]}")
  if [[ -f "$notes_task_tool" ]]; then
    notes_fetch_lock=(python3 "$notes_task_tool" with-fetch-lock --wait "$lock_wait_seconds" --phase syncdots --)
  fi
fi

# Notes publishes task branches by rebase and fast-forward, so main stays linear
# and task branches stay ancestors of main. Notes pulls with rebase too.
sync_repo() {
  local repo=$1
  local mode=${2:-rebase}
  local label=$3
  local status
  local dirty_paths
  local locked=()
  [[ $label == notes ]] && locked=("${notes_fetch_lock[@]}")

  [[ -d "$repo/.git" ]] || return 0

  # The check waits for the notes lock, so the phase starts before it and a dirty-checkout sync keeps that start.
  phase_begin "${label}_pull"
  dirty_paths=$(read_captured "${locked[@]}" git -C "$repo" status --short --untracked-files=no)
  status=$?
  if (( status != 0 )); then
    phase_end failed
    printf 'Failed to inspect tracked changes in %s (exit %d)\n' "$repo" "$status" >&2
    return "$status"
  fi
  if [[ -n "$dirty_paths" ]]; then
    phase_name="${label}_dirty_sync"
    set_phase "$phase_name"
    progress "Syncing committed changes in dirty checkout $repo"
    local helper
    if ! command -v python3 >/dev/null 2>&1; then
      printf 'Deferred sync of dirty checkout %s: python3 is required\n' "$repo" >&2
      return 1
    fi
    # syncdots is normally invoked through a symlink in ~/.local/bin.
    helper=$(python3 -c 'import os, sys; print(os.path.join(os.path.dirname(os.path.realpath(sys.argv[1])), "dots-sync-dirty.py"))' "${BASH_SOURCE[0]}") || return 1
    run_captured "${locked[@]}" python3 "$helper" "$repo" "$notes_repo/tmp/dots-sync" "$mode"
    status=$?
    if (( status != 0 )); then phase_end failed; else phase_end ok; fi
    return "$status"
  fi

  progress "Syncing $repo"
  # The probe, the pull and its rollback run in one locked command, so another writer cannot slip in before
  # the abort and only a rebase or merge this pull started is aborted: a lock timeout never runs the pull,
  # and an operation already under way is someone's work to keep, so the pull refuses to run beside it.
  # "$@" is the network time limit (none at a terminal). It also bounds the rebase or merge, which can wait
  # on a signing prompt.
  run_captured "${locked[@]}" bash -c '
    repo=$1 mode=$2; shift 2
    in_progress() {
      local d
      for d in rebase-merge rebase-apply; do
        [[ -e $(git -C "$repo" rev-parse --path-format=absolute --git-path "$d") ]] && return 0
      done
      git -C "$repo" rev-parse --verify --quiet MERGE_HEAD >/dev/null
    }
    # Unpublished merge commits are kept as they are. A plain rebase flattens them, replaying both sides one
    # commit at a time, and fails wherever a merge had resolved a conflict. So a branch level with, ahead of
    # or behind its upstream only fast-forwards (ahead, nothing changes), and only one that diverged is
    # rebased, with --rebase-merges. Naming no upstream keeps the rebase on --fork-point, as pull --rebase was.
    # A rebase or merge overwrites an ignored file that upstream starts tracking, so look first. A failed look
    # counts as a file in the way. The paths it writes are those upstream has and HEAD lacks (a local commit may
    # have untracked one) and those any replayed commit adds or changes. Each can take an untracked file at its own name,
    # everything untracked under a folder of that name, or an untracked file where it needs a folder.
    written_paths() {
      git -C "$repo" diff -z --name-only --no-renames --diff-filter=A HEAD "$1" &&
        git -C "$repo" log -z -m --no-show-signature --pretty=format: --name-only --no-renames --diff-filter=d "$1..HEAD"
    }
    local_file_in_the_way() {
      local path at rest found depth magic=literal fold
      # Where the filesystem folds case, a path that differs only in case from a tracked one is that file,
      # and git matches the other spelling of an untracked one.
      fold=$(git -C "$repo" config --bool core.ignorecase)
      [[ $fold == true ]] && magic=icase,literal
      written_paths "$1" >/dev/null || return 0
      while IFS= read -r -d "" path; do
        [[ -n $path ]] || continue
        at=$path
        while :; do
          # A real folder above the path is not in the way, and listing it would walk everything it holds.
          if [[ $at != "$path" && -d $repo/$at && ! -L $repo/$at ]]; then
            :
          elif [[ $fold == true || -e $repo/$at || -L $repo/$at ]]; then
            git -C "$repo" ls-files -z --others -- ":($magic)$at" >/dev/null || return 0
            depth=${at//[!\/]/}
            while IFS= read -r -d "" found; do
              # Above the path itself only a file there is in the way, not what its folder holds.
              rest=${found//[!\/]/}
              [[ $at == "$path" || ${#rest} -eq ${#depth} ]] || continue
              printf "Not integrating upstream into %s: %s is untracked there and upstream needs its place; move it, then sync again\n" "$repo" "$found" >&2
              return 0
            done < <(git -C "$repo" ls-files -z --others -- ":($magic)$at")
          fi
          [[ $at == */* ]] || break
          at=${at%/*}
        done
      done < <(written_paths "$1")
      return 1
    }
    pull() {
      local upstream
      "$@" git -C "$repo" fetch || return
      # A person may have started a rebase or merge while the fetch ran.
      ! in_progress || return 1
      upstream=$(git -C "$repo" rev-parse --verify "@{upstream}") || return
      if git -C "$repo" merge-base --is-ancestor "$upstream" HEAD ||
        git -C "$repo" merge-base --is-ancestor HEAD "$upstream"; then
        git -C "$repo" merge --ff-only --no-overwrite-ignore "$upstream"
      elif local_file_in_the_way "$upstream"; then
        return 1
      elif [[ $mode == merge ]]; then
        started=merge
        "$@" git -C "$repo" merge --no-edit "@{upstream}"
      else
        started=rebase
        "$@" git -C "$repo" -c rebase.autoStash=false rebase --rebase-merges
      fi
    }
    if in_progress; then
      printf "A rebase or merge is already under way in %s; finish or abort it, then sync again\n" "$repo" >&2
      exit 1
    fi
    started=
    pull "$@"; status=$?
    (( status == 0 )) && exit 0
    # Undo the rebase or merge this pull could not finish. Left in place, it detaches the branch and leaves
    # conflict markers in the checkout, and the dots checkout holds the syncdots and notes-task that the rest
    # of this sync and every later one run. The conflict is reported for a person to integrate instead.
    [[ -n $started ]] && in_progress || exit "$status"
    operation=$started
    conflicts=$(git -C "$repo" diff --name-only --diff-filter=U)
    if ! git -C "$repo" "$operation" --abort; then
      printf "Unable to abort the %s in %s; inspect and preserve the checkout\n" "$operation" "$repo" >&2
      exit "$status"
    fi
    branch=$(git -C "$repo" symbolic-ref -q --short HEAD)
    upstream=$(git -C "$repo" rev-parse --abbrev-ref "@{upstream}")
    tip=$(git -C "$repo" rev-parse --short HEAD)
    if [[ -n $conflicts ]]; then
      if [[ $operation == rebase ]]; then
        printf "Conflict: rebasing %s onto %s in %s stopped at\n" "$branch" "$upstream" "$repo" >&2
      else
        printf "Conflict: merging %s into %s in %s stopped at\n" "$upstream" "$branch" "$repo" >&2
      fi
      sed "s/^/  /" <<<"$conflicts" >&2
      printf "Aborted the %s: %s is back at %s, as before the pull, with no conflict markers.\n" "$operation" "$branch" "$tip" >&2
      printf "Integrate %s into %s by hand, resolving the conflict, then run syncdots again.\n" "$upstream" "$branch" >&2
    else
      printf "Aborted the unfinished %s in %s: %s is back at %s, as before the pull.\n" "$operation" "$repo" "$branch" "$tip" >&2
    fi
    exit "$status"' bash "$repo" "$mode" "${net_timeout[@]}"
  status=$?
  if (( status != 0 )); then
    phase_end failed
    printf 'Failed to sync %s during pull (exit %d)\n' "$repo" "$status" >&2
    return "$status"
  fi

  phase_end ok

  # The pull just refreshed the upstream ref. Any doubt (no upstream) still pushes.
  phase_begin "${label}_push"
  if [[ $(git -C "$repo" rev-list --count '@{u}..HEAD' 2>/dev/null) == 0 ]]; then
    phase_end skipped
    return 0
  fi
  run_captured "${locked[@]}" "${net_timeout[@]}" git -C "$repo" push
  status=$?
  if (( status != 0 )); then
    phase_end failed
    printf 'Failed to sync %s during push (exit %d)\n' "$repo" "$status" >&2
    return "$status"
  fi
  phase_end ok
}

sync_llm_skill_links() {
  phase_begin links
  if [[ "$notes_only" == 1 || "${DOTS_SYNC_SKIP_LLM_LINKS:-0}" == 1 || "$home_allowed" != 1 ]] ||
    [[ ! -f "$dots_repo/setup/llm.sh" || ! -d "$notes_repo" ]]; then
    phase_end skipped
    return 0
  fi

  local command=(env DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" DOTS_SETUP_ENV_ONLY=1 LLM_LINK_ONLY=1 bash "$dots_repo/setup/llm.sh")
  local status

  progress 'Refreshing agent guidance and reapplying skill links'
  run_captured "${command[@]}"
  status=$?
  if (( status != 0 )); then
    phase_end failed
    printf 'Failed to reapply configured agent skill links (exit %d)\n' "$status" >&2
    return "$status"
  fi
  phase_end ok
}

# Copies newer versions of already installed Herdr mods into the app; see herdr/README.md. Never
# fails the sync: it says what it could not do and the next sync tries again.
refresh_herdr_mods() {
  local script="$dots_repo/herdr/refresh-mods.py"
  [[ "$notes_only" != 1 && "$home_allowed" == 1 && -f "$script" ]] || return 0
  phase_begin herdr
  if python3 "$script" >&2; then
    phase_end ok
  else
    printf 'Herdr mods not refreshed, will retry on the next sync\n' >&2
    phase_end incomplete
  fi
}

dots_head_before=$(git -C "$dots_repo" rev-parse HEAD 2>/dev/null || :)
notes_head_before=$(git -C "$notes_repo" rev-parse HEAD 2>/dev/null || :)
sync_status=0
if [[ "$notes_only" != 1 ]]; then
  sync_repo "$dots_repo" rebase dots || sync_status=$?
fi
notes_status=0
sync_repo "$notes_repo" rebase notes || notes_status=$?
(( notes_status == 0 )) || sync_status=$notes_status
# Removes the /tmp folders of ended agent sessions; the notes script holds the proof and logs each removal.
# Never fails the sync. Turning pruning off turns this off too. The first sweep on a host only lists what it
# would remove. MACHINE_CLASS comes from setup/env.sh, as everywhere in dots, and is passed on to the script.
sweep_session_scratch() {
  local sweep="$notes_repo/agents/skills/agent-orchestrator/scripts/child_scratch.py"
  [[ "$notes_only" != 1 && "$home_allowed" == 1 && "$no_prune" -ne 1 && "${NOTES_TASK_ENABLE_PRUNE:-1}" == 1 ]] || return 0
  (( notes_status == 0 )) && [[ -f "$sweep" ]] && command -v python3 >/dev/null && command -v akagent >/dev/null || return 0
  phase_begin sweep
  if env DOTS_REPO="$dots_repo" DOTS_SETUP_ENV_ONLY=1 bash -c '
    [[ -f "$DOTS_REPO/setup/util.sh" ]] && source "$DOTS_REPO/setup/util.sh" >/dev/null
    export MACHINE_CLASS
    exec python3 "$1" sweep --from-sync' bash "$sweep" >&2; then
    phase_end ok
  else
    phase_end incomplete
  fi
}

# Gives each machine hc connects to from here a link back, where existing SSH keys and host keys allow it.
# Never fails the sync; the script says what it could not link.
link_hc_machines_back() {
  local check="$dots_repo/bin/hc-link-back.py"
  [[ "$notes_only" != 1 && "$home_allowed" == 1 && -f "$check" ]] && command -v python3 >/dev/null && command -v hc >/dev/null || return 0
  phase_begin link-back
  if python3 "$check"; then
    phase_end ok
  else
    phase_end incomplete
  fi
}

# Installs or updates the job that starts this machine's primary on mail; personal and work machines (primary-watch
# decides, and says nothing when there is nothing to do). Never fails the sync.
install_primary_watch() {
  local watch="$notes_repo/agents/skills/agent-orchestrator/scripts/primary-watch"
  [[ "$notes_only" != 1 && "$home_allowed" == 1 && -x "$watch" ]] || return 0
  (( notes_status == 0 )) && command -v python3 >/dev/null && command -v akagent >/dev/null && command -v hc >/dev/null || return 0
  phase_begin primary-watch
  if env DOTS_REPO="$dots_repo" DOTS_SETUP_ENV_ONLY=1 bash -c '
    [[ -f "$DOTS_REPO/setup/util.sh" ]] && source "$DOTS_REPO/setup/util.sh" >/dev/null
    export MACHINE_CLASS
    exec "$1" install --auto' bash "$watch" >&2; then
    phase_end ok
  else
    phase_end incomplete
  fi
}

# Deterministic notes task cleanup; never fails the sync itself. Quiet mode still
# reports retained leftovers and errors on stderr so they are not silently left behind.
notes_task="$dots_repo/bin/notes-task.py"
expire=0
if (( notes_status == 0 )) && [[ -d "$notes_repo/.git" && -f "$notes_task" ]]; then
  phase_begin prune
  if [[ "$no_prune" -eq 1 ]]; then
    printf 'Notes task pruning skipped (--no-prune); retained resources are unchanged by cleanup\n' >&2
    phase_end skipped
  elif [[ "${NOTES_TASK_ENABLE_PRUNE:-1}" == 0 ]]; then
    printf 'notes-task: pruning off (NOTES_TASK_ENABLE_PRUNE=0)\n' >&2
    phase_end held
  elif [[ "${NOTES_TASK_ENABLE_PRUNE:-1}" != 1 ]]; then
    # Like notes-task itself: a mistyped opt-out never deletes.
    printf 'notes-task: pruning held (NOTES_TASK_ENABLE_PRUNE must be 0 or 1)\n' >&2
    phase_end held
  else
    expire=1
    # Stdout is reserved for the sync result; retained leftovers and errors stay on stderr.
    if [[ $quiet -eq 1 ]]; then
      NOTES_REPO="$notes_repo" python3 "$notes_task" prune --no-expire >/dev/null
    else
      NOTES_REPO="$notes_repo" python3 "$notes_task" prune --no-expire >&2
    fi
    prune_status=$?
    if (( prune_status != 0 )); then
      printf 'Notes task prune incomplete (exit %d)\n' "$prune_status" >&2
      phase_end incomplete
    else
      phase_end ok
    fi
  fi
fi
sweep_session_scratch
link_hc_machines_back
install_primary_watch
sync_llm_skill_links || sync_status=$?
refresh_herdr_mods

dots_head_after=$(git -C "$dots_repo" rev-parse HEAD 2>/dev/null || :)
notes_head_after=$(git -C "$notes_repo" rev-parse HEAD 2>/dev/null || :)
sync_advanced=0
if (( sync_status == 0 )); then
  [[ -n "$dots_head_before" && "$dots_head_before" != "$dots_head_after" ]] && sync_advanced=1
  [[ -n "$notes_head_before" && "$notes_head_before" != "$notes_head_after" ]] && sync_advanced=1
  if [[ ( "$notes_only" != 1 || "${DOTS_SYNC_GUIDANCE_MARKER:-0}" == 1 ) && -n "$notes_head_before" && "$notes_head_before" != "$notes_head_after" ]]; then
    if [[ "$notes_only" == 1 && "$home_allowed" == 1 ]]; then
      env DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" DOTS_SETUP_ENV_ONLY=1 bash -c '
        source "$DOTS_REPO/setup/util.sh"
        python3 "$DOTS_REPO/bin/render-agent-guidance.py" --notes "$NOTES_REPO" --class "$MACHINE_CLASS"
      ' || sync_status=$?
    fi
    if (( sync_status == 0 )); then
      python3 "$dots_repo/bin/dots-guidance-marker.py" "$notes_repo" "$notes_head_before" "$notes_head_after" "$state_dir" || sync_status=$?
    fi
  fi
fi

warmup=not_needed
if (( sync_status == 0 && sync_advanced == 1 )) && [[ "$notes_only" != 1 && "$home_allowed" != 1 ]]; then
  warmup=skipped
elif (( sync_status == 0 && sync_advanced == 1 )) && [[ "$notes_only" != 1 ]]; then
  warmup=started
  warmup_log="$state_dir/warmup.log"
  detach "$warmup_log" "$dots_repo/bin/dots-sync.sh" --warmup-child
fi

# Retention expiry takes minutes, and `notes-task publish` waits for this sync while holding its lock: it runs
# on its own, after this one. It keeps two expiry runs apart itself and logs each removal to retention.log.
if (( expire )); then
  NOTES_REPO="$notes_repo" detach "$state_dir/expire.log" python3 "$notes_task" expire
fi

result=ok
(( sync_status == 0 )) || result=failed
printf 'sync:\n  result: %s\n  elapsed_s: %s\n  warmup: %s\n' "$result" "$(seconds_since "$sync_started")" "$warmup"
printf 'phases[%d]{name,status,seconds}:\n' "${#phase_rows[@]}"
printf '  %s\n' "${phase_rows[@]}"
if (( ${#failed_phases[@]} > 0 )); then
  printf 'help: fix the failure shown above (%s), then rerun `syncdots --verbose` for full output\n' "${failed_phases[*]}"
fi
exit "$sync_status"
