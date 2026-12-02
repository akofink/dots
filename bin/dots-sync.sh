#!/usr/bin/env bash

quiet=0
warmup_child=0
no_prune=0
for arg in "$@"; do
case "$arg" in
-h|--help)
  cat <<'EOF'
Usage: syncdots [--quiet] [--no-prune] [--warmup-child] [-h | --help]

Syncs the dots and notes repositories: pulls both with rebase, then
pushes. Running it is a side-effecting sync; --help only prints this text.

  --quiet         Run the sync with minimal output.
  --no-prune      Preserve all notes task worktrees, branches, and ignored evidence;
                  skip managed pruning for this invocation only.
  NOTES_TASK_ENABLE_PRUNE=1 opts in to managed pruning during the safety hold.

  --warmup-child  Internal: run the post-sync warmup child.
  -h, --help      Print this usage and exit without syncing.
EOF
  exit 0
  ;;
--quiet) quiet=1 ;;
--no-prune) no_prune=1 ;;
--warmup-child) quiet=1; warmup_child=1 ;;
*) printf 'Unknown syncdots argument: %s\n' "$arg" >&2; exit 2 ;;
esac
done

dots_repo=${DOTS_REPO:-"${DEV_REPOS:-"$HOME/dev/repos"}/dots"}
notes_repo=${NOTES_REPO:-"${DEV_REPOS:-"$HOME/dev/repos"}/notes"}
notes_only=${DOTS_SYNC_NOTES_ONLY:-0}
state_dir=${XDG_STATE_HOME:-"$HOME/.local/state"}/dots-sync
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
lock_hostname=$(hostname)
if [[ ! "$lock_wait_seconds" =~ ^[0-9]+$ || ! "$warmup_lock_wait_seconds" =~ ^[0-9]+$ ]]; then
  printf 'DOTS_SYNC_LOCK_WAIT and DOTS_WARMUP_LOCK_WAIT must be whole numbers of seconds\n' >&2
  exit 2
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

  while ! mkdir "$lock_dir" 2>/dev/null; do
    if [[ ! -d "$lock_dir" ]]; then
      printf 'Unable to acquire dots %s lock: %s\n' "$lock_label" "$lock_dir" >&2
      return 1
    fi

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
  use_sync_lock
  release_lock
  use_warmup_lock
  release_lock
}
trap cleanup_locks EXIT

# Setup reads both checkouts and writes links, so it holds the sync lock. The
# long updates hold only the warmup lock and never block a sync.
if [[ "$warmup_child" -eq 1 ]]; then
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

if ! acquire_lock; then
  exit 1
fi

if [[ $quiet -eq 1 ]]; then
  if ! date +%s > "$state_dir/last-attempt"; then
    printf 'Unable to record dots sync attempt: %s\n' "$state_dir/last-attempt" >&2
    exit 1
  fi
fi

# Notes publishes task branches by rebase and fast-forward, so main stays linear
# and task branches stay ancestors of main. Notes pulls with rebase too; an
# in-progress notes rebase is aborted on failure so publication can be retried.
sync_repo() {
  local repo=$1
  local mode=${2:-rebase}
  local abort_rebase=${3:-0}
  local status
  local dirty_paths
  local pull_args=(pull --rebase)
  [[ $mode == merge ]] && pull_args=(pull --no-rebase --no-edit)

  [[ -d "$repo/.git" ]] || return 0

  dirty_paths=$(git -C "$repo" status --short --untracked-files=no)
  status=$?
  if (( status != 0 )); then
    printf 'Failed to inspect tracked changes in %s (exit %d)\n' "$repo" "$status" >&2
    return "$status"
  fi
  if [[ -n "$dirty_paths" ]]; then
    [[ $quiet -eq 1 ]] || printf 'Syncing committed changes in dirty checkout %s\n' "$repo"
    local helper
    if ! command -v python3 >/dev/null 2>&1; then
      printf 'Deferred sync of dirty checkout %s: python3 is required\n' "$repo" >&2
      return 1
    fi
    # syncdots is normally invoked through a symlink in ~/.local/bin.
    helper=$(python3 -c 'import os, sys; print(os.path.join(os.path.dirname(os.path.realpath(sys.argv[1])), "dots-sync-dirty.py"))' "${BASH_SOURCE[0]}") || return 1
    python3 "$helper" "$repo" "$notes_repo/tmp/dots-sync" "$mode"
    return $?
  fi

  if [[ $quiet -eq 1 ]]; then
    git -C "$repo" -c rebase.autoStash=false "${pull_args[@]}" >/dev/null
  else
    printf 'Syncing %s\n' "$repo"
    git -C "$repo" -c rebase.autoStash=false "${pull_args[@]}"
  fi
  status=$?
  if (( status != 0 )); then
    if [[ "$abort_rebase" == 1 ]]; then
      local rebase_dir
      for rebase_dir in rebase-merge rebase-apply; do
        if [[ -e $(git -C "$repo" rev-parse --path-format=absolute --git-path "$rebase_dir") ]]; then
          if ! git -C "$repo" rebase --abort; then
            printf 'Unable to abort notes rebase in %s; inspect and preserve the integration checkout\n' "$repo" >&2
          fi
          break
        fi
      done
    fi
    if [[ "$mode" == merge ]] && git -C "$repo" rev-parse --verify --quiet MERGE_HEAD >/dev/null; then
      if ! git -C "$repo" merge --abort; then
        printf 'Unable to abort notes merge in %s; inspect and preserve the integration checkout\n' "$repo" >&2
      fi
    fi
    printf 'Failed to sync %s during pull (exit %d)\n' "$repo" "$status" >&2
    return "$status"
  fi

  if [[ $quiet -eq 1 ]]; then
    git -C "$repo" push >/dev/null
  else
    git -C "$repo" push
  fi
  status=$?
  if (( status != 0 )); then
    printf 'Failed to sync %s during push (exit %d)\n' "$repo" "$status" >&2
    return "$status"
  fi
}

sync_llm_skill_links() {
  [[ "$notes_only" == 1 || "${DOTS_SYNC_SKIP_LLM_LINKS:-0}" == 1 ]] && return 0
  [[ -f "$dots_repo/setup/llm.sh" && -d "$notes_repo" ]] || return 0

  local command=(env DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" DOTS_SETUP_ENV_ONLY=1 LLM_LINK_ONLY=1 bash "$dots_repo/setup/llm.sh")
  local status

  if [[ $quiet -eq 1 ]]; then
    "${command[@]}" >/dev/null
  else
    printf 'Reapplying configured agent skill links\n'
    "${command[@]}"
  fi
  status=$?
  if (( status != 0 )); then
    printf 'Failed to reapply configured agent skill links (exit %d)\n' "$status" >&2
    return "$status"
  fi
}

dots_head_before=$(git -C "$dots_repo" rev-parse HEAD 2>/dev/null || :)
notes_head_before=$(git -C "$notes_repo" rev-parse HEAD 2>/dev/null || :)
sync_status=0
if [[ "$notes_only" != 1 ]]; then
  set_phase dots_sync
  sync_repo "$dots_repo" || sync_status=$?
fi
notes_status=0
set_phase notes_sync
sync_repo "$notes_repo" rebase 1 || notes_status=$?
(( notes_status == 0 )) || sync_status=$notes_status
# Deterministic notes task cleanup; never fails the sync itself. Quiet mode still
# reports retained leftovers and errors on stderr so they are not silently left behind.
notes_task="$dots_repo/bin/notes-task.py"
set_phase prune
if (( notes_status == 0 )) && [[ -d "$notes_repo/.git" && -f "$notes_task" ]]; then
  if [[ "$no_prune" -eq 1 ]]; then
    printf 'Notes task pruning skipped (--no-prune); retained resources are unchanged by cleanup\n' >&2
  elif [[ "${NOTES_TASK_ENABLE_PRUNE:-}" != 1 ]]; then
    printf 'notes-task: pruning held pending safety fixes (opt in with NOTES_TASK_ENABLE_PRUNE=1)\n' >&2
  elif [[ $quiet -eq 1 ]]; then
    NOTES_REPO="$notes_repo" python3 "$notes_task" prune >/dev/null || printf 'Notes task prune incomplete (exit %d)\n' "$?" >&2
  else
    NOTES_REPO="$notes_repo" python3 "$notes_task" prune || printf 'Notes task prune skipped (exit %d)\n' "$?" >&2
  fi
fi
set_phase links
sync_llm_skill_links || sync_status=$?

dots_head_after=$(git -C "$dots_repo" rev-parse HEAD 2>/dev/null || :)
notes_head_after=$(git -C "$notes_repo" rev-parse HEAD 2>/dev/null || :)
sync_advanced=0
if (( sync_status == 0 )); then
  [[ -n "$dots_head_before" && "$dots_head_before" != "$dots_head_after" ]] && sync_advanced=1
  [[ -n "$notes_head_before" && "$notes_head_before" != "$notes_head_after" ]] && sync_advanced=1
  if [[ "$notes_only" != 1 && -n "$notes_head_before" && "$notes_head_before" != "$notes_head_after" ]]; then
    python3 "$dots_repo/bin/dots-guidance-marker.py" "$notes_repo" "$notes_head_before" "$notes_head_after" "$state_dir" || sync_status=$?
  fi
fi

if (( sync_status == 0 && sync_advanced == 1 )) && [[ "$notes_only" != 1 ]]; then
  warmup_log="$state_dir/warmup.log"
  nohup "$dots_repo/bin/dots-sync.sh" --warmup-child >> "$warmup_log" 2>&1 </dev/null &
fi
exit "$sync_status"
