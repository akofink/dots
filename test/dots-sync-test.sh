#!/usr/bin/env bash

set -euo pipefail
unset NOTES_TASK_ENABLE_PRUNE
export DOTS_SYNC_LOCK_WAIT=3
# Do not depend on the caller's init.defaultBranch (a CI runner has none).
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=init.defaultBranch GIT_CONFIG_VALUE_0=main

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
script="$repo_root/bin/dots-sync.sh"
tmpdir=$(mktemp -d "${TMPDIR:-/tmp}/dots-sync.XXXXXX")
trap 'rm -rf "$tmpdir"' EXIT
ln -s "$script" "$tmpdir/syncdots"
script="$tmpdir/syncdots"

setup_repo() {
  local name=$1
  local remote="$tmpdir/$name.git"
  local repo="$tmpdir/$name"

  git init --bare "$remote" >/dev/null
  git clone "$remote" "$repo" >/dev/null 2>&1
  git -C "$repo" config user.email test@example.com
  git -C "$repo" config user.name test
  printf '%s\n' "$name" > "$repo/README"
  git -C "$repo" add README
  git -C "$repo" commit -m "initial" >/dev/null
  git -C "$repo" push -u origin HEAD >/dev/null
  printf '%s\n' "$repo"
}

dots_repo=$(setup_repo dots)
notes_repo=$(setup_repo notes)
state_home="$tmpdir/state"
git_wrapper_dir="$tmpdir/bin"
git_started="$tmpdir/git-started"
mkdir -p "$git_wrapper_dir"
real_git=$(command -v git)
cat > "$git_wrapper_dir/git" <<'EOF'
#!/usr/bin/env bash
: > "$GIT_STARTED_FILE"
printf '%s\n' "$*" >> "$GIT_LOG_FILE"
exec "$REAL_GIT" "$@"
EOF
chmod +x "$git_wrapper_dir/git"

printf 'local dots\n' >> "$dots_repo/README"
git -C "$dots_repo" add README
git -C "$dots_repo" commit -m "local dots" >/dev/null
printf 'local notes\n' >> "$notes_repo/README"
git -C "$notes_repo" add README
git -C "$notes_repo" commit -m "local notes" >/dev/null
mkdir -p "$dots_repo/setup"
cat > "$dots_repo/setup/llm.sh" <<'EOF'
#!/usr/bin/env bash
printf 'reapplied\n' > "$NOTES_REPO/.sync-linked"
EOF
chmod +x "$dots_repo/setup/llm.sh"

mkdir -p "$state_home/dots-sync/lock"
(
  sleep 1
  [[ ! -e "$git_started" ]]
  rmdir "$state_home/dots-sync/lock"
) &
lock_holder=$!
git_log="$tmpdir/git.log"
PATH="$git_wrapper_dir:$PATH" \
  REAL_GIT="$real_git" GIT_STARTED_FILE="$git_started" GIT_LOG_FILE="$git_log" \
  XDG_STATE_HOME="$state_home" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" \
  "$script" --quiet
wait "$lock_holder"

[[ $(git -C "$dots_repo" rev-list --count '@{u}..') -eq 0 ]]
[[ $(git -C "$notes_repo" rev-list --count '@{u}..') -eq 0 ]]
[[ -f "$notes_repo/.sync-linked" ]]
[[ ! -e "$state_home/dots-sync/warmup.log" ]]
# Notes integrates upstream by rebase so main stays linear.
rg -q -- '/notes .*pull --rebase' "$git_log"
! rg -q -- '/notes .*pull --no-rebase' "$git_log"

# Nothing outgoing: no push is attempted, Git text stays hidden, and the result is on stdout.
: > "$git_log"
quiet_run() {
  PATH="$git_wrapper_dir:$PATH" REAL_GIT="$real_git" GIT_STARTED_FILE="$git_started" GIT_LOG_FILE="$git_log" \
    XDG_STATE_HOME="$state_home" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" "$@" 2>"$tmpdir/stderr"
}
idle_output=$(quiet_run)
! rg -q -- ' push$' "$git_log"
[[ "$idle_output" == $'sync:\n  result: ok\n  elapsed_s: '* && "$idle_output" == *'warmup: not_needed'* ]]
[[ "$idle_output" == *'phases[6]{name,status,seconds}:'* ]]
for row in lock_wait,ok dots_pull,ok dots_push,skipped notes_pull,ok notes_push,skipped links,ok; do
  [[ "$idle_output" == *"  $row,"* ]]
done
! rg -q 'Already up to date' "$tmpdir/stderr"
rg -q 'Syncing ' "$tmpdir/stderr"
quiet_run --quiet >/dev/null
[[ ! -s "$tmpdir/stderr" ]] || ! rg -q 'Syncing |Already up to date' "$tmpdir/stderr"
quiet_run --verbose >/dev/null
rg -q 'Already up to date' "$tmpdir/stderr"

# A rejected push is still reported, with Git's own text.
printf 'rejected notes\n' >> "$notes_repo/README"
git -C "$notes_repo" commit -qam 'rejected notes'
printf '#!/bin/sh\necho rejected-by-remote >&2\nexit 1\n' > "$tmpdir/notes.git/hooks/pre-receive"
chmod +x "$tmpdir/notes.git/hooks/pre-receive"
if rejected_output=$(quiet_run --quiet); then
  echo 'a rejected push was reported as success' >&2; exit 1
fi
[[ "$rejected_output" == *'result: failed'* && "$rejected_output" == *'  notes_push,failed,'* ]]
rg -q 'rejected-by-remote' "$tmpdir/stderr"
rg -q 'Failed to sync .* during push' "$tmpdir/stderr"
rm "$tmpdir/notes.git/hooks/pre-receive"
quiet_run --quiet >/dev/null
[[ $(git -C "$notes_repo" rev-list --count '@{u}..') -eq 0 ]]

# Notes-only publication does not push dots, refresh operator skill links, or start warmup.
printf 'local-only dots\n' >> "$dots_repo/README"
git -C "$dots_repo" commit -am 'local-only dots' >/dev/null
dots_head=$(git -C "$dots_repo" rev-parse HEAD)
external_notes="$tmpdir/external-notes"
git clone "$tmpdir/notes.git" "$external_notes" >/dev/null 2>&1
git -C "$external_notes" config user.email test@example.com
git -C "$external_notes" config user.name test
printf 'incoming notes\n' >> "$external_notes/README"
git -C "$external_notes" commit -am 'incoming notes' >/dev/null
git -C "$external_notes" push >/dev/null
rm "$notes_repo/.sync-linked"
notes_only_state="$tmpdir/notes-only-state"
DOTS_SYNC_NOTES_ONLY=1 XDG_STATE_HOME="$notes_only_state" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" \
  "$script" --quiet
[[ $(git -C "$dots_repo" rev-parse HEAD) == "$dots_head" ]]
[[ $(git -C "$dots_repo" rev-list --count '@{u}..') -eq 1 ]]
[[ $(git -C "$notes_repo" rev-list --count '@{u}..') -eq 0 ]]
[[ $(git -C "$notes_repo" show HEAD:README) == *'incoming notes'* ]]
[[ ! -e "$notes_repo/.sync-linked" ]]
[[ ! -e "$notes_only_state/dots-sync/warmup.log" ]]
[[ ! -e "$notes_only_state/dots-sync/guidance-changed" ]]

# A canonical notes-only publication still records incoming guidance changes.
mkdir -p "$external_notes/agents"
printf 'personal guidance\n' > "$external_notes/agents/global-personal.md"
printf '# Standing directions\n\n## d-all123\n\n- scope: everywhere\n- text: Verify before delivery.\n' > "$external_notes/agents/directions.md"
git -C "$external_notes" add agents/global-personal.md agents/directions.md
git -C "$external_notes" commit -qm 'incoming guidance'
git -C "$external_notes" push -q
mkdir -p "$dots_repo/bin"
cp "$repo_root/bin/dots-guidance-marker.py" "$repo_root/bin/render-agent-guidance.py" "$dots_repo/bin/"
cp "$repo_root/setup/util.sh" "$repo_root/setup/env.sh" "$dots_repo/setup/"
DOTS_SYNC_NOTES_ONLY=1 DOTS_SYNC_GUIDANCE_MARKER=1 XDG_STATE_HOME="$notes_only_state" \
  HOME="$tmpdir/home" MACHINE_CLASS=personal DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --quiet >/dev/null
[[ -e "$notes_only_state/dots-sync/guidance-changed" ]]
grep -Fq 'Verify before delivery.' "$tmpdir/home/.config/dots/agents/global-personal.md"
[[ ! -e "$notes_only_state/dots-sync/warmup.log" ]]

# Explicit preservation skips only pruning, regardless of flag order or notes-only lane.
mkdir -p "$dots_repo/bin"
cat > "$dots_repo/bin/notes-task.py" <<'EOF'
import os, sys
from pathlib import Path
assert sys.argv[1:] == ['prune']
Path(os.environ['PRUNE_LOG_FILE']).write_text('pruned')
EOF
prune_log="$tmpdir/prune.log"
for order in '--quiet --no-prune' '--no-prune --quiet'; do
  # Intentional splitting: test both orders of these two fixed flags.
  # shellcheck disable=SC2086
  skip_output=$(NOTES_TASK_ENABLE_PRUNE=1 PRUNE_LOG_FILE="$prune_log" DOTS_SYNC_NOTES_ONLY=1 XDG_STATE_HOME="$tmpdir/preserve-state" \
    DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" $order 2>&1)
  [[ "$skip_output" == *'pruning skipped (--no-prune)'* ]]
  [[ ! -e "$prune_log" ]]
done
hold_output=$(PRUNE_LOG_FILE="$prune_log" DOTS_SYNC_NOTES_ONLY=1 XDG_STATE_HOME="$tmpdir/default-prune-state" \
  DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --quiet 2>&1)
[[ "$hold_output" == *'notes-task: pruning held pending safety fixes (opt in with NOTES_TASK_ENABLE_PRUNE=1)'* ]]
[[ ! -e "$prune_log" ]]
NOTES_TASK_ENABLE_PRUNE=1 PRUNE_LOG_FILE="$prune_log" DOTS_SYNC_NOTES_ONLY=1 \
  XDG_STATE_HOME="$tmpdir/opt-in-state" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --quiet
[[ $(<"$prune_log") == pruned ]]
rm "$prune_log"
PRUNE_LOG_FILE="$prune_log" XDG_STATE_HOME="$tmpdir/full-preserve-state" \
  DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --no-prune --quiet
[[ ! -e "$prune_log" ]]
[[ -f "$notes_repo/.sync-linked" ]]
# Unknown options fail before state or Git mutation, not silently ignore a misspelled safety flag.
if XDG_STATE_HOME="$tmpdir/unknown-state" "$script" --no-prun >/dev/null 2>&1; then
  echo 'unknown preservation flag was accepted' >&2; exit 1
fi
[[ ! -e "$tmpdir/unknown-state" ]]
help_output=$(XDG_STATE_HOME="$tmpdir/help-state" "$script" --no-prune --help)
[[ "$help_output" == *'--no-prune'* && ! -e "$tmpdir/help-state" ]]
rm "$dots_repo/bin/notes-task.py"

# An unattended pull that hangs is stopped, with prompts disabled, and frees the lock.
if command -v timeout >/dev/null || command -v gtimeout >/dev/null; then
  mkdir "$tmpdir/hang-bin"
  real_git=$(command -v git)
  cat > "$tmpdir/hang-bin/git" <<EOF
#!/usr/bin/env bash
if [[ " \$* " == *' pull '* ]]; then
  printf '%s %s\n' "\$GIT_TERMINAL_PROMPT" "\$GCM_INTERACTIVE" > "$tmpdir/hang-env"
  exec sleep 60
fi
exec "$real_git" "\$@"
EOF
  chmod +x "$tmpdir/hang-bin/git"
  hang_started=$SECONDS
  if hang_output=$(PATH="$tmpdir/hang-bin:$PATH" DOTS_SYNC_GIT_TIMEOUT=1 DOTS_SYNC_NOTES_ONLY=1 XDG_STATE_HOME="$tmpdir/hang-state" \
    DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --quiet 2>&1); then
    echo 'hung pull was reported as success' >&2; exit 1
  fi
  (( SECONDS - hang_started < 30 ))
  [[ "$hang_output" == *'during pull (exit 124)'* ]]
  [[ $(<"$tmpdir/hang-env") == '0 never' ]]
  [[ ! -e "$tmpdir/hang-state/dots-sync/lock" ]]
fi

lock_state="$tmpdir/lock-tests"
lock_dir="$lock_state/dots-sync/lock"
lock_host=$(hostname)
process_start_time() {
  ps -p "$1" -o lstart= 2>/dev/null | awk '{$1 = $1; print}'
}
run_with_lock() {
  local state=$1 status
  set +e
  lock_output=$(XDG_STATE_HOME="$state" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --quiet 2>&1)
  status=$?
  set -e
  return "$status"
}

# A lock with a dead recorded owner is reclaimed and reported.
mkdir -p "$lock_dir"
printf '999999999\t%s\tdead process\n' "$lock_host" > "$lock_dir/owner"
run_with_lock "$lock_state" || { printf '%s\n' "$lock_output" >&2; exit 1; }
[[ "$lock_output" == *'Reclaimed stale dots sync lock'* ]]
[[ ! -e "$lock_dir" ]]

# A live owner is not displaced.
mkdir -p "$lock_dir"
printf '%s\t%s\t%s\n' "$$" "$lock_host" "$(process_start_time "$$")" > "$lock_dir/owner"
printf 'notes_sync\t%s\n' "$(( $(date +%s) - 40 ))" > "$lock_dir/status"
lock_started=$(date +%s)
if run_with_lock "$lock_state"; then
  printf 'sync unexpectedly acquired a live-owner lock\n' >&2
  exit 1
fi
(( $(date +%s) - lock_started >= 2 ))
# The holder, phase and age are shown while waiting and again on timeout.
[[ "$lock_output" == *"dots sync lock held by pid $$ (phase notes_sync, age 4"* ]]
[[ "$lock_output" == *'error: dots sync lock held'* ]]
[[ "$lock_output" == *"holder_pid: $$"* && "$lock_output" == *'phase: notes_sync'* && "$lock_output" == *'age_s: 4'* ]]
[[ -d "$lock_dir" && -f "$lock_dir/owner" ]]
rm -rf "$lock_dir"

# An ownerless lock older than the grace period is reclaimed.
mkdir -p "$lock_dir"
touch -t 200001010000 "$lock_dir"
run_with_lock "$lock_state" || { printf '%s\n' "$lock_output" >&2; exit 1; }
[[ "$lock_output" == *'Reclaimed stale dots sync lock'* ]]
[[ ! -e "$lock_dir" ]]

# A stale reclaim marker is abandoned and can be recovered.
mkdir -p "$lock_dir/reclaim"
touch -t 200001010000 "$lock_dir/reclaim" "$lock_dir"
run_with_lock "$lock_state" || { printf '%s\n' "$lock_output" >&2; exit 1; }
[[ "$lock_output" == *'Reclaimed stale dots sync lock'* ]]
[[ ! -e "$lock_dir" ]]

# A fresh reclaim marker still serializes active reclaimers.
mkdir -p "$lock_dir/reclaim"
if run_with_lock "$lock_state"; then
  printf 'sync unexpectedly acquired a fresh reclaim-marker lock\n' >&2
  exit 1
fi
[[ "$lock_output" == *'error: dots sync lock held'* ]]
[[ -d "$lock_dir/reclaim" ]]
rm -rf "$lock_dir"

# A fresh ownerless lock remains protected by the startup grace period.
mkdir -p "$lock_dir"
if run_with_lock "$lock_state"; then
  printf 'sync unexpectedly acquired a fresh ownerless lock\n' >&2
  exit 1
fi
[[ "$lock_output" == *'error: dots sync lock held'* ]]
[[ -d "$lock_dir" ]]
rm -rf "$lock_dir"

# A holder can release the lock between sync's failed mkdir and its look at the path, which
# stopped repeated runs of this test. This mkdir fails on the held lock, then releases it at once.
race_bin="$tmpdir/race-bin"
race_released="$tmpdir/race-released"
real_mkdir=$(command -v mkdir)
mkdir "$race_bin"
cat > "$race_bin/mkdir" <<EOF
#!/usr/bin/env bash
if [[ "\$*" == "$lock_dir" && -d "$lock_dir" && ! -e "$race_released" ]]; then
  "$real_mkdir" "\$@"
  status=\$?
  rmdir "$lock_dir"
  : > "$race_released"
  exit "\$status"
fi
exec "$real_mkdir" "\$@"
EOF
chmod +x "$race_bin/mkdir"
mkdir -p "$lock_dir"
PATH="$race_bin:$PATH" run_with_lock "$lock_state" || { printf '%s\n' "$lock_output" >&2; exit 1; }
# Bash 3.2, macOS's own, does not exit on a failed [[ ]] under set -e, so these checks exit themselves.
[[ -e "$race_released" && ! -e "$lock_dir" ]] || { printf 'the mkdir race did not run, or sync left its lock behind\n' >&2; exit 1; }

# A lock path that can never become the lock directory is still a failure, reported with
# mkdir's reason, not retried forever or waited on as a held lock.
: > "$lock_dir"
if run_with_lock "$lock_state"; then
  printf 'sync unexpectedly acquired a lock path holding a file\n' >&2
  exit 1
fi
[[ "$lock_output" == *'Unable to acquire dots sync lock'* && "$lock_output" == *'mkdir: '* &&
  "$lock_output" != *'lock held'* && -f "$lock_dir" ]] ||
  { printf "a file at the lock path was not reported with mkdir's reason:\n%s\n" "$lock_output" >&2; exit 1; }
rm "$lock_dir"

# Untracked files do not block a sync.
printf 'another agent report\n' > "$notes_repo/new-report.md"
PATH="$git_wrapper_dir:$PATH" \
  REAL_GIT="$real_git" GIT_STARTED_FILE="$git_started" GIT_LOG_FILE="$git_log" \
  XDG_STATE_HOME="$tmpdir/untracked-state" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" \
  "$script" --quiet

# Unrelated tracked dirt is preserved while committed history and links sync.
# Require this sync to refresh the links, not a marker from an earlier run.
rm -f "$notes_repo/.sync-linked"
printf 'uncommitted notes edit\n' >> "$notes_repo/README"
: > "$git_log"
set +e
failure_output=$(PATH="$git_wrapper_dir:$PATH" \
  REAL_GIT="$real_git" GIT_STARTED_FILE="$git_started" GIT_LOG_FILE="$git_log" \
  XDG_STATE_HOME="$tmpdir/dirty-state" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" \
  "$script" 2>&1)
failure_status=$?
set -e
[[ $failure_status -eq 0 ]] || { printf '%s\n' "$failure_output" >&2; exit 1; }
[[ $failure_output == *'Syncing committed changes in dirty checkout'* ]]
[[ $(git -C "$notes_repo" diff -- README) == *'uncommitted notes edit'* ]]
[[ $(git -C "$dots_repo" rev-list --count '@{u}..') -eq 0 ]]
[[ -f "$notes_repo/.sync-linked" ]]
[[ $(rg -c 'pull --rebase$' "$git_log") -eq 1 ]]
if rg -- '--autostash| stash ' "$git_log"; then
  printf 'Synchronization must not stash local edits\n' >&2
  exit 1
fi

# Git failures are reported instead of being mistaken for a successful sync.
git -C "$notes_repo" remote set-url origin "$tmpdir/missing-remote.git"
set +e
failure_output=$(XDG_STATE_HOME="$tmpdir/failure-state" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --quiet 2>&1)
failure_status=$?
set -e
[[ $failure_status -ne 0 ]]
[[ $failure_output == *'Deferred dirty-checkout synchronization'* ]]

# A fast-forward launches a detached warmup that holds the sync lock only for setup.
advance_repo=$(setup_repo advance)
advance_notes=$(setup_repo advance-notes)
mkdir -p "$advance_repo/bin"
cp "$script" "$advance_repo/bin/dots-sync.sh"
cat > "$advance_repo/bin/dots-warmup.sh" <<'EOF'
#!/usr/bin/env bash
case "$1" in
  setup)
    [[ -r "$XDG_STATE_HOME/dots-sync/lock/owner" ]] && printf 'setup-locked\n' >> "$WARMUP_MARKER"
    ;;
  update)
    printf 'update-start\n' >> "$WARMUP_MARKER"
    while [[ ! -e "$WARMUP_RELEASE" ]]; do sleep 0.1; done
    printf 'update-end\n' >> "$WARMUP_MARKER"
    ;;
esac
EOF
chmod +x "$advance_repo/bin/dots-warmup.sh"
external="$tmpdir/external"
git clone "$tmpdir/advance.git" "$external" >/dev/null 2>&1
git -C "$external" config user.email test@example.com
git -C "$external" config user.name test
push_incoming() {
  printf '%s\n' "$1" >> "$external/README"
  git -C "$external" commit -am "$1" >/dev/null
  git -C "$external" push >/dev/null
}
advance_state="$tmpdir/advance-state"
export WARMUP_MARKER="$tmpdir/warmup-marker" WARMUP_RELEASE="$tmpdir/warmup-release"
: > "$WARMUP_MARKER"
advance_sync() {
  XDG_STATE_HOME="$advance_state" DOTS_REPO="$advance_repo" NOTES_REPO="$advance_notes" "$script" "$@"
}
wait_for() {
  for _ in {1..100}; do
    eval "$1" && return 0
    sleep 0.1
  done
  printf 'timed out waiting for: %s\n' "$1" >&2
  return 1
}
push_incoming incoming
advance_sync --quiet
wait_for 'rg -q update-start "$WARMUP_MARKER"'
[[ -r "$advance_state/dots-sync/warmup-lock/owner" ]]
[[ ! -e "$advance_state/dots-sync/lock" ]]
# Another sync proceeds during the updates; its warmup queues behind the first.
push_incoming more
DOTS_SYNC_LOCK_WAIT=0 advance_sync --quiet
sleep 1
[[ $(<"$WARMUP_MARKER") == $'setup-locked\nupdate-start' ]]
: > "$WARMUP_RELEASE"
wait_for '[[ $(rg -c update-end "$WARMUP_MARKER") == 2 ]]'
[[ $(<"$WARMUP_MARKER") == $'setup-locked\nupdate-start\nupdate-end\nsetup-locked\nupdate-start\nupdate-end' ]]
wait_for '[[ ! -e "$advance_state/dots-sync/warmup-lock" && ! -e "$advance_state/dots-sync/lock" ]]'

# A child that was handed the sync lock by an older parent adopts it instead of waiting on itself.
legacy_state="$tmpdir/legacy-state"
mkdir -p "$legacy_state/dots-sync/lock"
: > "$WARMUP_MARKER"
XDG_STATE_HOME="$legacy_state" DOTS_REPO="$advance_repo" NOTES_REPO="$advance_notes" DOTS_SYNC_LOCK_WAIT=2 \
  LEGACY_HOST="$(hostname)" bash -c '
  start=$(ps -p "$$" -o lstart= | awk "{\$1 = \$1; print}")
  printf "%s\t%s\t%s\n" "$$" "$LEGACY_HOST" "$start" > "$XDG_STATE_HOME/dots-sync/lock/owner"
  exec "$0" --warmup-child' "$script"
[[ $(<"$WARMUP_MARKER") == $'setup-locked\nupdate-start\nupdate-end' ]]
[[ ! -e "$legacy_state/dots-sync/lock" && ! -e "$legacy_state/dots-sync/warmup-lock" ]]
unset WARMUP_MARKER WARMUP_RELEASE

# A conflicting upstream notes rebase is aborted cleanly so publication can be retried.
conflict_notes=$(setup_repo conflict-notes)
conflict_remote="$tmpdir/conflict-notes.git"
conflict_external="$tmpdir/conflict-external"
git clone "$conflict_remote" "$conflict_external" >/dev/null 2>&1
git -C "$conflict_external" config user.email test@example.com
git -C "$conflict_external" config user.name test
printf 'local conflicting content\n' >> "$conflict_notes/README"
git -C "$conflict_notes" commit -am 'local conflicting notes' >/dev/null
local_conflict_head=$(git -C "$conflict_notes" rev-parse HEAD)
printf 'remote conflicting content\n' >> "$conflict_external/README"
git -C "$conflict_external" commit -am 'remote conflicting notes' >/dev/null
git -C "$conflict_external" push >/dev/null
set +e
conflict_output=$(DOTS_SYNC_NOTES_ONLY=1 XDG_STATE_HOME="$tmpdir/conflict-state" \
  DOTS_REPO="$tmpdir/missing-dots" NOTES_REPO="$conflict_notes" "$script" --quiet 2>&1)
conflict_status=$?
set -e
[[ $conflict_status -ne 0 ]]
[[ "$conflict_output" == *'Failed to sync'* ]]
[[ $(git -C "$conflict_notes" rev-parse HEAD) == "$local_conflict_head" ]]
[[ ! -e "$(git -C "$conflict_notes" rev-parse --path-format=absolute --git-path rebase-merge)" ]]
[[ ! -e "$(git -C "$conflict_notes" rev-parse --path-format=absolute --git-path rebase-apply)" ]]
[[ -z $(git -C "$conflict_notes" status --porcelain) ]]
[[ $(git -C "$conflict_remote" show main:README) == *'remote conflicting content'* ]]

# Missing repositories are intentionally harmless for a portable shell setup.
XDG_STATE_HOME="$tmpdir/missing-state" DOTS_REPO="$tmpdir/missing-dots" NOTES_REPO="$tmpdir/missing-notes" "$script" --quiet
