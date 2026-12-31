#!/usr/bin/env bash

set -euo pipefail
unset NOTES_TASK_ENABLE_PRUNE
export DOTS_SYNC_LOCK_WAIT=3
# Do not depend on the caller's init.defaultBranch (a CI runner has none).
export GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=init.defaultBranch GIT_CONFIG_VALUE_0=main

repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
# shellcheck source=test/assert.sh
source "$repo_root/test/assert.sh"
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
  [[ ! -e "$git_started" ]] || assertion_failed 'sync ran Git before the existing lock was released'
  rmdir "$state_home/dots-sync/lock"
) &
lock_holder=$!
git_log="$tmpdir/git.log"
PATH="$git_wrapper_dir:$PATH" \
  REAL_GIT="$real_git" GIT_STARTED_FILE="$git_started" GIT_LOG_FILE="$git_log" \
  XDG_STATE_HOME="$state_home" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" \
  "$script" --quiet
wait "$lock_holder"

[[ $(git -C "$dots_repo" rev-list --count '@{u}..') -eq 0 ]] ||
  assertion_failed 'sync did not push the local dots commit'
[[ $(git -C "$notes_repo" rev-list --count '@{u}..') -eq 0 ]] ||
  assertion_failed 'sync did not push the local notes commit'
[[ -f "$notes_repo/.sync-linked" ]] || assertion_failed 'sync did not reapply the skill links'
[[ ! -e "$state_home/dots-sync/warmup.log" ]] ||
  assertion_failed 'a push without new incoming changes started warmup'

# Nothing outgoing: no push is attempted, Git text stays hidden, and the result is on stdout.
: > "$git_log"
quiet_run() {
  PATH="$git_wrapper_dir:$PATH" REAL_GIT="$real_git" GIT_STARTED_FILE="$git_started" GIT_LOG_FILE="$git_log" \
    XDG_STATE_HOME="$state_home" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" "$@" 2>"$tmpdir/stderr"
}
idle_output=$(quiet_run)
assert_no_match rg -q -- ' push$' "$git_log"
[[ "$idle_output" == $'sync:\n  result: ok\n  elapsed_s: '* && "$idle_output" == *'warmup: not_needed'* ]] ||
  assertion_failed 'the idle sync summary did not report success and no warmup'
[[ "$idle_output" == *'phases[6]{name,status,seconds}:'* ]] ||
  assertion_failed 'the idle sync summary did not report six phases'
for row in lock_wait,ok dots_pull,ok dots_push,skipped notes_pull,ok notes_push,skipped links,ok; do
  [[ "$idle_output" == *"  $row,"* ]] || assertion_failed "idle sync summary omitted $row"
done
assert_no_match rg -q 'Already up to date' "$tmpdir/stderr"
rg -q 'Syncing ' "$tmpdir/stderr"
quiet_run --quiet >/dev/null
assert_no_match rg -q 'Syncing |Already up to date' "$tmpdir/stderr"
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
[[ "$rejected_output" == *'result: failed'* && "$rejected_output" == *'  notes_push,failed,'* ]] ||
  assertion_failed 'the rejected push was not marked as a failed notes push in the summary'
rg -q 'rejected-by-remote' "$tmpdir/stderr"
rg -q 'Failed to sync .* during push' "$tmpdir/stderr"
rm "$tmpdir/notes.git/hooks/pre-receive"
quiet_run --quiet >/dev/null
[[ $(git -C "$notes_repo" rev-list --count '@{u}..') -eq 0 ]] ||
  assertion_failed 'sync did not retry the notes push after the remote recovered'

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
# Diverged from the incoming commit, so the sync has to integrate it.
printf 'local notes\n' > "$notes_repo/local-notes.md"
git -C "$notes_repo" add local-notes.md
git -C "$notes_repo" commit -qm 'local notes beside incoming'
rm "$notes_repo/.sync-linked"
notes_only_state="$tmpdir/notes-only-state"
DOTS_SYNC_NOTES_ONLY=1 XDG_STATE_HOME="$notes_only_state" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" \
  "$script" --quiet
[[ $(git -C "$dots_repo" rev-parse HEAD) == "$dots_head" ]] ||
  assertion_failed 'notes-only sync moved the dots commit'
[[ $(git -C "$dots_repo" rev-list --count '@{u}..') -eq 1 ]] ||
  assertion_failed 'notes-only sync pushed the local dots commit'
[[ $(git -C "$notes_repo" rev-list --count '@{u}..') -eq 0 ]] ||
  assertion_failed 'notes-only sync left notes commits unpublished'
[[ $(git -C "$notes_repo" show HEAD:README) == *'incoming notes'* ]] ||
  assertion_failed 'notes-only sync did not integrate upstream notes'
# Notes integrates upstream by rebase, never a merge commit, so main stays linear.
[[ $(git -C "$notes_repo" rev-list --merges --count HEAD) -eq 0 ]] ||
  assertion_failed 'notes-only sync merged instead of rebasing'
[[ ! -e "$notes_repo/.sync-linked" ]] || assertion_failed 'notes-only sync reapplied skill links'
[[ ! -e "$notes_only_state/dots-sync/warmup.log" ]] || assertion_failed 'notes-only sync started warmup'
[[ ! -e "$notes_only_state/dots-sync/guidance-changed" ]] ||
  assertion_failed 'notes-only sync recorded a guidance change without the marker option'

# A canonical notes-only publication still records incoming guidance changes.
git -C "$external_notes" pull -q --ff-only
mkdir -p "$external_notes/agents"
printf 'personal guidance\n' > "$external_notes/agents/global-personal.md"
printf '# Standing directions\n\n## d-all123\n\n- scope: everywhere\n- text: Verify before delivery.\n' > "$external_notes/agents/directions.md"
git -C "$external_notes" add agents/global-personal.md agents/directions.md
git -C "$external_notes" commit -qm 'incoming guidance'
git -C "$external_notes" push -q
mkdir -p "$dots_repo/bin"
cp "$repo_root/bin/dots-guidance-marker.py" "$repo_root/bin/render-agent-guidance.py" "$dots_repo/bin/"
cp "$repo_root/setup/util.sh" "$repo_root/setup/env.sh" "$repo_root/setup/home-guard.sh" "$dots_repo/setup/"
DOTS_SYNC_NOTES_ONLY=1 DOTS_SYNC_GUIDANCE_MARKER=1 XDG_STATE_HOME="$notes_only_state" \
  HOME="$tmpdir/home" MACHINE_CLASS=personal DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --quiet >/dev/null
[[ -e "$notes_only_state/dots-sync/guidance-changed" ]] ||
  assertion_failed 'notes-only sync did not record the incoming guidance change'
grep -Fq 'Verify before delivery.' "$tmpdir/home/.config/dots/agents/global-personal.md"
[[ ! -e "$notes_only_state/dots-sync/warmup.log" ]] ||
  assertion_failed 'the guidance marker run started warmup'

# Explicit preservation skips only pruning, regardless of flag order or notes-only lane.
mkdir -p "$dots_repo/bin"
cat > "$dots_repo/bin/notes-task.py" <<'EOF'
import os, sys
from pathlib import Path
if sys.argv[1:] == ['expire']:
    log = os.environ['PRUNE_LOG_FILE'] + '.expire'
    Path(log + '.part').write_text('expired')
    os.replace(log + '.part', log)
else:
    assert sys.argv[1:] == ['prune', '--no-expire']
    Path(os.environ['PRUNE_LOG_FILE']).write_text('pruned')
EOF
prune_log="$tmpdir/prune.log"
# The sync starts expiry in the background and does not wait for it.
wait_for_expiry() {
  local tries
  for ((tries = 0; tries < 100; tries++)); do
    [[ -e "$prune_log.expire" ]] && break
    sleep 0.1
  done
  [[ -e "$prune_log.expire" && $(<"$prune_log.expire") == expired ]]
}
for order in '--quiet --no-prune' '--no-prune --quiet'; do
  # Intentional splitting: test both orders of these two fixed flags.
  # shellcheck disable=SC2086
  skip_output=$(NOTES_TASK_ENABLE_PRUNE=1 PRUNE_LOG_FILE="$prune_log" DOTS_SYNC_NOTES_ONLY=1 XDG_STATE_HOME="$tmpdir/preserve-state" \
    DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" $order 2>&1)
  [[ "$skip_output" == *'pruning skipped (--no-prune)'* ]] ||
    assertion_failed 'the preservation flag was not reported'
  [[ ! -e "$prune_log" ]] || assertion_failed 'the preservation flag allowed pruning'
  [[ ! -e "$tmpdir/preserve-state/dots-sync/expire.log" ]] || assertion_failed 'the preservation flag allowed expiry'
done
off_output=$(NOTES_TASK_ENABLE_PRUNE=0 PRUNE_LOG_FILE="$prune_log" DOTS_SYNC_NOTES_ONLY=1 \
  XDG_STATE_HOME="$tmpdir/off-state" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --quiet 2>&1)
[[ "$off_output" == *'notes-task: pruning off (NOTES_TASK_ENABLE_PRUNE=0)'* ]] ||
  assertion_failed 'turning pruning off was not reported'
[[ ! -e "$prune_log" ]] || assertion_failed 'pruning ran while turned off'
held_output=$(NOTES_TASK_ENABLE_PRUNE=false PRUNE_LOG_FILE="$prune_log" DOTS_SYNC_NOTES_ONLY=1 \
  XDG_STATE_HOME="$tmpdir/held-state" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --quiet 2>&1)
[[ "$held_output" == *'notes-task: pruning held (NOTES_TASK_ENABLE_PRUNE must be 0 or 1)'* ]] ||
  assertion_failed 'a mistyped pruning switch was not reported'
[[ ! -e "$prune_log" ]] || assertion_failed 'a mistyped pruning switch allowed pruning'
# Cleanup on every machine by default (requested): an unset switch prunes.
PRUNE_LOG_FILE="$prune_log" DOTS_SYNC_NOTES_ONLY=1 \
  XDG_STATE_HOME="$tmpdir/default-prune-state" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --quiet
[[ $(<"$prune_log") == pruned ]] || assertion_failed 'pruning did not run by default'
wait_for_expiry || assertion_failed 'a sync that pruned did not start expiry'
rm "$prune_log" "$prune_log.expire"
for state in off-state held-state; do
  [[ ! -e "$tmpdir/$state/dots-sync/expire.log" ]] || assertion_failed 'expiry started while pruning was off or held'
done
PRUNE_LOG_FILE="$prune_log" XDG_STATE_HOME="$tmpdir/full-preserve-state" \
  DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --no-prune --quiet
[[ ! -e "$prune_log" ]] || assertion_failed 'the preservation flag allowed pruning in a full sync'
[[ -f "$notes_repo/.sync-linked" ]] || assertion_failed 'the preservation flag also skipped skill links'
# The session scratch sweep runs in a full sync only, with the machine class, and never fails the sync.
sweep_log="$tmpdir/sweep.log"
sweep_dir="$notes_repo/agents/skills/agent-orchestrator/scripts"
mkdir -p "$sweep_dir" "$tmpdir/sweep-bin"
cat > "$sweep_dir/child_scratch.py" <<'EOF'
import os, sys
with open(os.environ['SWEEP_LOG_FILE'], 'a') as log:
    log.write(' '.join(sys.argv[1:]) + ' ' + os.environ.get('MACHINE_CLASS', '') + '\n')
sys.exit(int(os.environ.get('SWEEP_EXIT', '0')))
EOF
printf '#!/bin/sh\nexit 0\n' > "$tmpdir/sweep-bin/akagent"
chmod +x "$tmpdir/sweep-bin/akagent"
sweep_sync() {
  PATH="$tmpdir/sweep-bin:$PATH" PRUNE_LOG_FILE="$prune_log" SWEEP_LOG_FILE="$sweep_log" MACHINE_CLASS=work \
    HOME="$tmpdir/home" XDG_STATE_HOME="$tmpdir/sweep-state" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" "$@" 2>&1
}
sweep_sync --no-prune --quiet >/dev/null
NOTES_TASK_ENABLE_PRUNE=0 sweep_sync --quiet >/dev/null
DOTS_SYNC_NOTES_ONLY=1 sweep_sync --quiet >/dev/null
[[ ! -e "$sweep_log" ]] || assertion_failed 'the scratch sweep ran while skipped'
sweep_output=$(sweep_sync --quiet)
[[ $(<"$sweep_log") == 'sweep --from-sync work' ]] || assertion_failed 'a full sync did not run the scratch sweep'
[[ "$sweep_output" == *'  sweep,ok,'* ]] || assertion_failed 'the scratch sweep phase was not reported'
sweep_output=$(SWEEP_EXIT=1 sweep_sync --quiet) || assertion_failed 'a failed scratch sweep failed the sync'
[[ "$sweep_output" == *'  sweep,incomplete,'* ]] || assertion_failed 'a failed scratch sweep was not reported'
rm -rf "$notes_repo/agents/skills" "$prune_log"

# The link-back check runs in a full sync where hc and the script exist, and never fails the sync.
link_log="$tmpdir/link.log"
printf '#!/bin/sh\nexit 0\n' > "$tmpdir/sweep-bin/hc"
chmod +x "$tmpdir/sweep-bin/hc"
mkdir -p "$dots_repo/bin"
printf 'import os\nopen(os.environ["LINK_LOG_FILE"], "a").write("checked\\n")\nraise SystemExit(int(os.environ.get("LINK_EXIT", "0")))\n' \
  > "$dots_repo/bin/hc-link-back.py"
DOTS_SYNC_NOTES_ONLY=1 LINK_LOG_FILE="$link_log" sweep_sync --quiet >/dev/null
[[ ! -e "$link_log" ]] || assertion_failed 'the link-back check ran in a notes-only sync'
link_output=$(LINK_LOG_FILE="$link_log" sweep_sync --quiet)
[[ $(<"$link_log") == checked && "$link_output" == *'  link-back,ok,'* ]] || assertion_failed 'a full sync did not check links back'
link_output=$(LINK_EXIT=1 LINK_LOG_FILE="$link_log" sweep_sync --quiet) || assertion_failed 'a failed link-back check failed the sync'
[[ "$link_output" == *'  link-back,incomplete,'* ]] || assertion_failed 'a failed link-back check was not reported'
rm "$dots_repo/bin/hc-link-back.py" "$tmpdir/sweep-bin/hc"

# Unknown options fail before state or Git mutation, not silently ignore a misspelled safety flag.
if XDG_STATE_HOME="$tmpdir/unknown-state" "$script" --no-prun >/dev/null 2>&1; then
  echo 'unknown preservation flag was accepted' >&2; exit 1
fi
[[ ! -e "$tmpdir/unknown-state" ]] || assertion_failed 'an invalid flag created sync state'
help_output=$(XDG_STATE_HOME="$tmpdir/help-state" "$script" --no-prune --help)
[[ "$help_output" == *'--no-prune'* && ! -e "$tmpdir/help-state" ]] ||
  assertion_failed 'help omitted the preservation flag or created sync state'
rm "$dots_repo/bin/notes-task.py"

# An unattended pull that hangs is stopped, with prompts disabled, and frees the lock.
if command -v timeout >/dev/null || command -v gtimeout >/dev/null; then
  mkdir "$tmpdir/hang-bin"
  real_git=$(command -v git)
  cat > "$tmpdir/hang-bin/git" <<EOF
#!/usr/bin/env bash
if [[ " \$* " == *' fetch '* ]]; then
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
  (( SECONDS - hang_started < 30 )) || assertion_failed 'the hung pull took at least 30 seconds to stop'
  [[ "$hang_output" == *'during pull (exit 124)'* ]] ||
    assertion_failed 'the hung pull did not report a timeout'
  [[ $(<"$tmpdir/hang-env") == '0 never' ]] ||
    assertion_failed 'the hung pull ran with credential prompts enabled'
  [[ ! -e "$tmpdir/hang-state/dots-sync/lock" ]] || assertion_failed 'the hung pull left the sync lock behind'
else
  printf 'dots-sync-test: skipped the hung pull case (no timeout or gtimeout)\n'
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
[[ "$lock_output" == *'Reclaimed stale dots sync lock'* ]] ||
  assertion_failed 'sync did not report reclaiming the dead owner lock'
[[ ! -e "$lock_dir" ]] || assertion_failed 'sync left the reclaimed dead owner lock behind'

# A live owner is not displaced.
mkdir -p "$lock_dir"
printf '%s\t%s\t%s\n' "$$" "$lock_host" "$(process_start_time "$$")" > "$lock_dir/owner"
printf 'notes_sync\t%s\n' "$(( $(date +%s) - 40 ))" > "$lock_dir/status"
lock_started=$(date +%s)
if run_with_lock "$lock_state"; then
  printf 'sync unexpectedly acquired a live-owner lock\n' >&2
  exit 1
fi
(( $(date +%s) - lock_started >= 2 )) || assertion_failed 'sync did not wait for the live owner lock'
# The holder, phase and age are shown while waiting and again on timeout.
[[ "$lock_output" == *"dots sync lock held by pid $$ (phase notes_sync, age 4"* ]] ||
  assertion_failed 'the wait message omitted the live owner, phase or phase age'
[[ "$lock_output" == *'error: dots sync lock held'* ]] ||
  assertion_failed 'the wait did not report a lock timeout'
[[ "$lock_output" == *"holder_pid: $$"* && "$lock_output" == *'phase: notes_sync'* && "$lock_output" == *'age_s: 4'* ]] ||
  assertion_failed 'the timeout omitted the live owner, phase or phase age'
[[ -d "$lock_dir" && -f "$lock_dir/owner" ]] || assertion_failed 'sync displaced the live owner lock'
rm -rf "$lock_dir"

# An ownerless lock older than the grace period is reclaimed.
mkdir -p "$lock_dir"
touch -t 200001010000 "$lock_dir"
run_with_lock "$lock_state" || { printf '%s\n' "$lock_output" >&2; exit 1; }
[[ "$lock_output" == *'Reclaimed stale dots sync lock'* ]] ||
  assertion_failed 'sync did not report reclaiming the ownerless lock'
[[ ! -e "$lock_dir" ]] || assertion_failed 'sync left the reclaimed ownerless lock behind'

# A stale reclaim marker is abandoned and can be recovered.
mkdir -p "$lock_dir/reclaim"
touch -t 200001010000 "$lock_dir/reclaim" "$lock_dir"
run_with_lock "$lock_state" || { printf '%s\n' "$lock_output" >&2; exit 1; }
[[ "$lock_output" == *'Reclaimed stale dots sync lock'* ]] ||
  assertion_failed 'sync did not report reclaiming the stale reclaim marker'
[[ ! -e "$lock_dir" ]] || assertion_failed 'sync left the stale reclaim marker behind'

# A fresh reclaim marker still serializes active reclaimers.
mkdir -p "$lock_dir/reclaim"
if run_with_lock "$lock_state"; then
  printf 'sync unexpectedly acquired a fresh reclaim-marker lock\n' >&2
  exit 1
fi
[[ "$lock_output" == *'error: dots sync lock held'* ]] ||
  assertion_failed 'sync did not report waiting on the fresh reclaim marker'
[[ -d "$lock_dir/reclaim" ]] || assertion_failed 'sync removed the fresh reclaim marker'
rm -rf "$lock_dir"

# A fresh ownerless lock remains protected by the startup grace period.
mkdir -p "$lock_dir"
if run_with_lock "$lock_state"; then
  printf 'sync unexpectedly acquired a fresh ownerless lock\n' >&2
  exit 1
fi
[[ "$lock_output" == *'error: dots sync lock held'* ]] ||
  assertion_failed 'sync did not report waiting on the fresh ownerless lock'
[[ -d "$lock_dir" ]] || assertion_failed 'sync removed the fresh ownerless lock'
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
[[ -e "$race_released" && ! -e "$lock_dir" ]] || assertion_failed 'the mkdir race did not run, or sync left its lock behind'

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
[[ $failure_output == *'Syncing committed changes in dirty checkout'* ]] ||
  assertion_failed 'sync did not report committed changes in the dirty checkout'
[[ $(git -C "$notes_repo" diff -- README) == *'uncommitted notes edit'* ]] ||
  assertion_failed 'sync lost the uncommitted notes edit'
[[ $failure_output == *'Refreshing agent guidance and reapplying skill links'* ]] ||
  assertion_failed 'dirty-checkout sync did not report reapplying skill links'
[[ $(git -C "$dots_repo" rev-list --count '@{u}..') -eq 0 ]] ||
  assertion_failed 'dirty-checkout sync did not push dots'
[[ -f "$notes_repo/.sync-linked" ]] || assertion_failed 'dirty-checkout sync did not reapply skill links'
[[ $(rg -c -F -x -- "-C $dots_repo fetch" "$git_log") -eq 1 ]] ||
  assertion_failed 'the clean dots checkout was not pulled once'
assert_no_match rg -q -F -x -- "-C $notes_repo fetch" "$git_log"
assert_no_match rg -q -- '--autostash| stash ' "$git_log"

# Git failures are reported instead of being mistaken for a successful sync.
git -C "$notes_repo" remote set-url origin "$tmpdir/missing-remote.git"
set +e
failure_output=$(XDG_STATE_HOME="$tmpdir/failure-state" DOTS_REPO="$dots_repo" NOTES_REPO="$notes_repo" "$script" --quiet 2>&1)
failure_status=$?
set -e
[[ $failure_status -ne 0 ]] || assertion_failed 'sync reported success when the notes remote was missing'
[[ $failure_output == *'Deferred dirty-checkout synchronization'* ]] ||
  assertion_failed 'sync did not report deferring the dirty checkout'

# A fast-forward launches a detached warmup that holds the sync lock only for setup.
advance_repo=$(setup_repo advance)
advance_notes=$(setup_repo advance-notes)
mkdir -p "$advance_repo/bin"
cp "$script" "$advance_repo/bin/dots-sync.sh"
cat > "$advance_repo/bin/dots-warmup.sh" <<'EOF'
#!/usr/bin/env bash
case "$1" in
  setup)
    [[ -z "${WARMUP_ORIGIN:-}" ]] ||
      printf '%s %s\n' "${HC_SCOPE-unset}" "$(ps -o pgid= -p "$$" | tr -d ' ')" > "$WARMUP_ORIGIN"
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
[[ -r "$advance_state/dots-sync/warmup-lock/owner" ]] ||
  assertion_failed 'warmup did not hold its own lock during updates'
[[ ! -e "$advance_state/dots-sync/lock" ]] || assertion_failed 'warmup held the sync lock during updates'
# Another sync proceeds during the updates; its warmup queues behind the first.
push_incoming more
DOTS_SYNC_LOCK_WAIT=0 advance_sync --quiet
sleep 1
[[ $(<"$WARMUP_MARKER") == $'setup-locked\nupdate-start' ]] ||
  assertion_failed 'the second warmup started before the first updater finished'
: > "$WARMUP_RELEASE"
wait_for '[[ $(rg -c update-end "$WARMUP_MARKER") == 2 ]]'
[[ $(<"$WARMUP_MARKER") == $'setup-locked\nupdate-start\nupdate-end\nsetup-locked\nupdate-start\nupdate-end' ]] ||
  assertion_failed 'warmup setup and updates did not run in order'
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
[[ $(<"$WARMUP_MARKER") == $'setup-locked\nupdate-start\nupdate-end' ]] ||
  assertion_failed 'legacy warmup did not run setup and update in order'
[[ ! -e "$legacy_state/dots-sync/lock" && ! -e "$legacy_state/dots-sync/warmup-lock" ]] ||
  assertion_failed 'legacy warmup left a lock behind'

# `hc exec` ends the caller's process group and whatever carries its HC_SCOPE; the warmup has neither.
: > "$WARMUP_MARKER"
: > "$WARMUP_RELEASE"
export WARMUP_ORIGIN="$tmpdir/warmup-origin"
push_incoming scoped
HC_SCOPE=fixture-scope advance_sync --quiet
wait_for 'rg -q update-end "$WARMUP_MARKER"'
read -r warmup_scope warmup_group < "$WARMUP_ORIGIN"
[[ $warmup_scope == unset ]] || assertion_failed 'the warmup kept the HC_SCOPE that hc exec ends it by'
[[ $warmup_group != "$(ps -o pgid= -p "$$" | tr -d ' ')" ]] ||
  assertion_failed "the warmup stayed in its caller's process group"
wait_for '[[ ! -e "$advance_state/dots-sync/warmup-lock" && ! -e "$advance_state/dots-sync/lock" ]]'
unset WARMUP_MARKER WARMUP_RELEASE WARMUP_ORIGIN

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
[[ $conflict_status -ne 0 ]] || assertion_failed 'sync reported success despite a conflicting notes rebase'
[[ "$conflict_output" == *'Failed to sync'* ]] ||
  assertion_failed 'sync did not report the notes rebase conflict'
[[ $(git -C "$conflict_notes" rev-parse HEAD) == "$local_conflict_head" ]] ||
  assertion_failed 'the failed rebase changed local notes history'
[[ ! -e "$(git -C "$conflict_notes" rev-parse --path-format=absolute --git-path rebase-merge)" ]] ||
  assertion_failed 'the failed rebase left rebase-merge state'
[[ ! -e "$(git -C "$conflict_notes" rev-parse --path-format=absolute --git-path rebase-apply)" ]] ||
  assertion_failed 'the failed rebase left rebase-apply state'
[[ -z $(git -C "$conflict_notes" status --porcelain) ]] ||
  assertion_failed 'the failed rebase left the notes checkout dirty'
[[ $(git -C "$conflict_remote" show main:README) == *'remote conflicting content'* ]] ||
  assertion_failed 'the failed rebase changed the upstream notes commit'

# A rebase a person started while the fetch ran is theirs: the failed pull leaves it in place.
theirs=$(setup_repo theirs)
git -C "$theirs" commit --allow-empty -m 'local work' >/dev/null
mkdir -p "$tmpdir/theirs-bin"
cat > "$tmpdir/theirs-bin/git" <<'EOF'
#!/usr/bin/env bash
if [[ "$*" == *" fetch" && ! -e "$THEIRS_FLAG" ]]; then
  : > "$THEIRS_FLAG"
  "$REAL_GIT" -C "$THEIRS_REPO" rebase --force-rebase -x false HEAD~1 >/dev/null 2>&1
fi
exec "$REAL_GIT" "$@"
EOF
chmod +x "$tmpdir/theirs-bin/git"
set +e
PATH="$tmpdir/theirs-bin:$PATH" REAL_GIT="$real_git" THEIRS_REPO="$theirs" THEIRS_FLAG="$tmpdir/theirs-flag" \
  DOTS_SYNC_NOTES_ONLY=1 XDG_STATE_HOME="$tmpdir/theirs-state" DOTS_REPO="$tmpdir/missing-dots" \
  NOTES_REPO="$theirs" "$script" --quiet >/dev/null 2>&1
theirs_status=$?
set -e
[[ -e "$tmpdir/theirs-flag" ]] || assertion_failed 'the stand-in rebase never started'
[[ $theirs_status -ne 0 ]] || assertion_failed 'sync reported success beside a rebase started during its fetch'
[[ -d "$theirs/.git/rebase-merge" ]] || assertion_failed 'sync aborted a rebase it did not start'

# A fast-forward never overwrites an ignored local file that upstream now tracks.
ignored=$(setup_repo ignored)
git clone "$tmpdir/ignored.git" "$tmpdir/ignored-external" >/dev/null 2>&1
git -C "$tmpdir/ignored-external" config user.email test@example.com
git -C "$tmpdir/ignored-external" config user.name test
printf 'upstream\n' > "$tmpdir/ignored-external/local.env"
git -C "$tmpdir/ignored-external" add local.env
git -C "$tmpdir/ignored-external" commit -m 'track local.env' >/dev/null
git -C "$tmpdir/ignored-external" push >/dev/null
printf 'local.env\n' >> "$ignored/.git/info/exclude"
printf 'mine\n' > "$ignored/local.env"
set +e
DOTS_SYNC_NOTES_ONLY=1 XDG_STATE_HOME="$tmpdir/ignored-state" DOTS_REPO="$tmpdir/missing-dots" \
  NOTES_REPO="$ignored" "$script" --quiet >/dev/null 2>&1
ignored_status=$?
set -e
[[ $(<"$ignored/local.env") == mine ]] || assertion_failed 'sync overwrote an ignored local file'
[[ $ignored_status -ne 0 ]] || assertion_failed 'sync reported success without integrating upstream'

# Nor does a rebase: a branch with its own commit refuses the same ignored file.
ignored_diverged=$(setup_repo ignored-diverged)
git clone "$tmpdir/ignored-diverged.git" "$tmpdir/ignored-diverged-external" >/dev/null 2>&1
git -C "$tmpdir/ignored-diverged-external" config user.email test@example.com
git -C "$tmpdir/ignored-diverged-external" config user.name test
printf 'upstream\n' > "$tmpdir/ignored-diverged-external/local.env"
git -C "$tmpdir/ignored-diverged-external" add local.env
git -C "$tmpdir/ignored-diverged-external" commit -m 'track local.env' >/dev/null
git -C "$tmpdir/ignored-diverged-external" push >/dev/null
git -C "$ignored_diverged" commit --allow-empty -m 'local work' >/dev/null
printf 'local.env\n' >> "$ignored_diverged/.git/info/exclude"
printf 'mine\n' > "$ignored_diverged/local.env"
set +e
ignored_output=$(DOTS_SYNC_NOTES_ONLY=1 XDG_STATE_HOME="$tmpdir/ignored-diverged-state" DOTS_REPO="$tmpdir/missing-dots" \
  NOTES_REPO="$ignored_diverged" "$script" --quiet 2>&1)
ignored_status=$?
set -e
[[ $(<"$ignored_diverged/local.env") == mine ]] || assertion_failed 'a rebase overwrote an ignored local file'
[[ $ignored_status -ne 0 && "$ignored_output" == *local.env* ]] || assertion_failed 'sync did not name the file in the way'

# A rebase also writes over an ignored file a local commit untracked, one standing where upstream needs a folder,
# and everything ignored under a folder upstream turns into a file. Each stops the sync, naming the file.
# $1 name, $2 the file in the way, $3 base commit, $4 upstream change, $5 local change, $6 ignorecase
diverged_case() {
  local name=$1 kept=$2 repo external output status=0
  repo=$(setup_repo "$name")
  (cd "$repo" && eval "$3" && git add -A && git commit -qm base --allow-empty && git push -q)
  external="$tmpdir/$name-external"
  git clone -q "$tmpdir/$name.git" "$external"
  git -C "$external" config user.email test@example.com
  git -C "$external" config user.name test
  (cd "$external" && eval "$4" && git add -A && git commit -qm upstream && git push -q)
  (cd "$repo" && eval "$5" && git commit -qm 'local work' --allow-empty)
  [[ -z "${6:-}" ]] || git -C "$repo" config core.ignorecase true
  printf '*.ign\n%s\n' "$kept" >> "$repo/.git/info/exclude"
  mkdir -p "$repo/$(dirname -- "$kept")"
  printf 'mine\n' > "$repo/$kept"
  output=$(DOTS_SYNC_NOTES_ONLY=1 XDG_STATE_HOME="$tmpdir/$name-state" DOTS_REPO="$tmpdir/missing-dots" \
    NOTES_REPO="$repo" "$script" --quiet 2>&1) || status=$?
  [[ -f "$repo/$kept" && $(<"$repo/$kept") == mine ]] || assertion_failed "$name: sync overwrote $kept"
  [[ $status -ne 0 && "$output" == *"$kept"* ]] || assertion_failed "$name: sync did not stop and name $kept: $output"
}
diverged_case untracked local.env 'echo base > local.env' 'echo upstream >> local.env' 'git rm -q --cached local.env'
diverged_case replayed local.env : 'echo u > other' \
  'echo mine > local.env && git add local.env && git commit -qm add && git rm -q --cached local.env'
diverged_case modified f.env 'echo base > f.env' 'git rm -q f.env' \
  'echo mod >> f.env && git commit -qam mod && git rm -q --cached f.env'
# log.showSignature prints into the log output, next to the paths of a signed commit.
ssh-keygen -q -t ed25519 -N '' -f "$tmpdir/signing-key"
diverged_case signed local.env : 'echo u > other' \
  'git config gpg.format ssh && git config user.signingkey "$tmpdir/signing-key.pub" && git config log.showSignature true &&
   echo mine > local.env && git add local.env && git commit -qS -m add && git rm -q --cached local.env'
diverged_case parent cache : 'mkdir cache && echo u > cache/file' :
diverged_case folder conf/secret.ign 'mkdir conf && echo t > conf/tracked' 'rm -r conf && echo file > conf' :
diverged_case parent-case Cache : 'mkdir cache && echo u > cache/file' : icase
diverged_case folder-case conf/secret.ign 'mkdir conf && echo t > conf/tracked' 'rm -r conf && echo file > Conf' : icase

# Where names differ only in case one file, a case-only rename is the tracked file, not a local one in the way.
# Elsewhere a link stands in for the second spelling a case-insensitive filesystem answers to.
renamed=$(setup_repo renamed)
git clone "$tmpdir/renamed.git" "$tmpdir/renamed-external" >/dev/null 2>&1
git -C "$tmpdir/renamed-external" config user.email test@example.com
git -C "$tmpdir/renamed-external" config user.name test
git -C "$tmpdir/renamed-external" mv README readme
git -C "$tmpdir/renamed-external" commit -m 'case rename' >/dev/null
git -C "$tmpdir/renamed-external" push >/dev/null
git -C "$renamed" commit --allow-empty -m 'local work' >/dev/null
git -C "$renamed" config core.ignorecase true
printf 'readme\n' >> "$renamed/.git/info/exclude"
[[ -e "$renamed/readme" ]] || ln -s README "$renamed/readme"
renamed_output=$(DOTS_SYNC_NOTES_ONLY=1 XDG_STATE_HOME="$tmpdir/renamed-state" DOTS_REPO="$tmpdir/missing-dots" \
  NOTES_REPO="$renamed" "$script" --quiet 2>&1) ||
  assertion_failed "sync refused a case-only rename: $renamed_output"

# A conflicting dots rebase is aborted too, and the conflict reported for a person to integrate. Left in
# progress, it detached the branch and put conflict markers in the notes-task the same sync went on to run.
conflict_dots=$(setup_repo conflict-dots)
conflict_dots_notes=$(setup_repo conflict-dots-notes)
conflict_dots_external="$tmpdir/conflict-dots-external"
notes_task_stand_in() {
  printf '# notes-task stand-in, %s wording\n' "$1"
  cat <<'EOF'
import os, sys
from pathlib import Path
if sys.argv[1:] == ['expire']:
    sys.exit(0)
assert sys.argv[1:] == ['prune', '--no-expire']
Path(os.environ['PRUNE_LOG_FILE']).write_text('pruned')
EOF
}
mkdir -p "$conflict_dots/bin"
notes_task_stand_in first > "$conflict_dots/bin/notes-task.py"
git -C "$conflict_dots" add bin/notes-task.py
git -C "$conflict_dots" commit -qm 'add notes-task'
git -C "$conflict_dots" push -q
git clone -q "$tmpdir/conflict-dots.git" "$conflict_dots_external"
git -C "$conflict_dots_external" config user.email test@example.com
git -C "$conflict_dots_external" config user.name test
notes_task_stand_in upstream > "$conflict_dots_external/bin/notes-task.py"
git -C "$conflict_dots_external" commit -qam 'upstream wording'
git -C "$conflict_dots_external" push -q
notes_task_stand_in local > "$conflict_dots/bin/notes-task.py"
git -C "$conflict_dots" commit -qam 'local wording'
conflict_dots_head=$(git -C "$conflict_dots" rev-parse HEAD)
printf 'local notes beside the dots conflict\n' >> "$conflict_dots_notes/README"
git -C "$conflict_dots_notes" commit -qam 'local notes beside the dots conflict'
prune_log="$tmpdir/conflict-dots-prune.log"
set +e
conflict_output=$(PRUNE_LOG_FILE="$prune_log" XDG_STATE_HOME="$tmpdir/conflict-dots-state" \
  DOTS_REPO="$conflict_dots" NOTES_REPO="$conflict_dots_notes" "$script" --quiet 2>&1)
conflict_status=$?
set -e
[[ $conflict_status -ne 0 && "$conflict_output" == *'  dots_pull,failed,'* ]] ||
  assertion_failed 'sync did not fail the dots pull on a conflicting rebase'
[[ "$conflict_output" == *"Conflict: rebasing main onto origin/main in $conflict_dots stopped at"$'\n  bin/notes-task.py\n'* ]] ||
  assertion_failed 'sync did not report the conflicting dots path'
[[ "$conflict_output" == *'Integrate origin/main into main by hand'* ]] ||
  assertion_failed 'sync did not leave integrating the dots conflict to a person'
[[ $(git -C "$conflict_dots" symbolic-ref -q HEAD) == refs/heads/main &&
  $(git -C "$conflict_dots" rev-parse HEAD) == "$conflict_dots_head" ]] ||
  assertion_failed 'the dots checkout was not returned to its branch tip'
[[ ! -e "$(git -C "$conflict_dots" rev-parse --path-format=absolute --git-path rebase-merge)" ]] ||
  assertion_failed 'the failed dots rebase left rebase-merge state'
[[ -z $(git -C "$conflict_dots" status --porcelain --untracked-files=no) ]] ||
  assertion_failed 'the failed dots rebase left conflict markers or changes in the checkout'
[[ "$conflict_output" == *'  notes_pull,ok,'* && "$conflict_output" == *'  prune,ok,'* && $(<"$prune_log") == pruned ]] ||
  { printf 'the notes sync after the dots conflict did not run the restored notes-task:\n%s\n' "$conflict_output" >&2; exit 1; }
[[ $(git -C "$conflict_dots_notes" rev-list --count '@{u}..') -eq 0 ]] ||
  assertion_failed 'the dots conflict kept the notes commit from being published'

# Unpublished merge commits are published as they are, never flattened. A plain `pull --rebase` replayed both
# sides of a merge that had resolved a conflict, hit that conflict again and published nothing.
merges_repo=$(setup_repo merges)
merges_remote="$tmpdir/merges.git"
merges_sync() {
  XDG_STATE_HOME="$tmpdir/merges-state" DOTS_REPO="$merges_repo" NOTES_REPO="$tmpdir/missing-notes" "$script" --quiet
}
git -C "$merges_repo" switch -qc side
printf 'side\n' > "$merges_repo/README"
git -C "$merges_repo" commit -qam 'side change'
git -C "$merges_repo" switch -q main
printf 'local\n' > "$merges_repo/README"
git -C "$merges_repo" commit -qam 'local change'
if git -C "$merges_repo" merge -q --no-ff side >/dev/null 2>&1; then
  assertion_failed 'the fixture merge did not conflict'
fi
printf 'resolved\n' > "$merges_repo/README"
git -C "$merges_repo" commit -qam 'merge side, resolving README'
merge_head=$(git -C "$merges_repo" rev-parse HEAD)
merges_sync >/dev/null || assertion_failed 'sync did not publish unpublished merge commits'
[[ $(git -C "$merges_repo" rev-parse HEAD) == "$merge_head" ]] ||
  assertion_failed 'sync rewrote merge commits it only had to push'
[[ $(git --git-dir="$merges_remote" rev-parse main) == "$merge_head" ]] ||
  assertion_failed 'sync did not push the merge commit as it was'

# A branch that diverged from its upstream is rebased with its merge commits, not flattened.
merges_external="$tmpdir/merges-external"
git clone -q "$merges_remote" "$merges_external"
git -C "$merges_external" config user.email test@example.com
git -C "$merges_external" config user.name test
printf 'incoming\n' > "$merges_external/incoming"
git -C "$merges_external" add incoming
git -C "$merges_external" commit -qm 'incoming change'
git -C "$merges_external" push -q
incoming_head=$(git -C "$merges_external" rev-parse HEAD)
git -C "$merges_repo" switch -qc side2
printf 'side2\n' > "$merges_repo/side2"
git -C "$merges_repo" add side2
git -C "$merges_repo" commit -qm 'side2 change'
git -C "$merges_repo" switch -q main
printf 'local2\n' > "$merges_repo/local2"
git -C "$merges_repo" add local2
git -C "$merges_repo" commit -qm 'local2 change'
git -C "$merges_repo" merge -q --no-ff -m 'merge side2' side2
merges_sync >/dev/null || assertion_failed 'sync did not publish a diverged branch with a merge commit'
[[ $(git --git-dir="$merges_remote" rev-parse main) == "$(git -C "$merges_repo" rev-parse HEAD)" ]] ||
  assertion_failed 'sync did not push the rebased branch'
git -C "$merges_repo" merge-base --is-ancestor "$incoming_head" HEAD ||
  assertion_failed 'sync did not integrate the incoming commit'
[[ $(git -C "$merges_repo" rev-list --merges --count "$incoming_head..HEAD") -eq 1 ]] ||
  assertion_failed 'sync flattened the merge commit while rebasing'
[[ $(git -C "$merges_repo" show HEAD:side2) == side2 && $(git -C "$merges_repo" show HEAD:local2) == local2 ]] ||
  assertion_failed 'the rebased merge lost a side'

# A sync with fixture repos but the real HOME inherited must not run links, setup or updates there.
# Incident: such a sync started the real warmup child, which relinked home and upgraded packages.
# DOTS_REAL_HOME stands in for the account's home, so this never touches the real one.
guard_home="$tmpdir/guard-home"
guard_ran="$tmpdir/guard-ran"
mkdir -p "$guard_home/dev/repos"
guard_dots=$(setup_repo guard-dots)
mkdir -p "$guard_dots/bin" "$guard_dots/setup"
cp "$script" "$guard_dots/bin/dots-sync.sh"
printf '#!/usr/bin/env bash\nprintf "warmup %%s\\n" "$1" >> "%s"\n' "$guard_ran" > "$guard_dots/bin/dots-warmup.sh"
printf '#!/usr/bin/env bash\nprintf "links\\n" >> "%s"\n' "$guard_ran" > "$guard_dots/setup/llm.sh"
chmod +x "$guard_dots/bin/dots-warmup.sh" "$guard_dots/setup/llm.sh"
git -C "$guard_dots" add bin setup
git -C "$guard_dots" commit -qm 'fixture entry points'
git -C "$guard_dots" push -q
guard_notes=$(setup_repo guard-notes)
git clone -q "$tmpdir/guard-dots.git" "$guard_home/dev/repos/dots"
git clone -q "$tmpdir/guard-notes.git" "$guard_home/dev/repos/notes"
guard_external="$tmpdir/guard-external"
git clone -q "$tmpdir/guard-dots.git" "$guard_external"
git -C "$guard_external" config user.email test@example.com
git -C "$guard_external" config user.name test
guard_push() {
  printf 'incoming\n' >> "$guard_external/README"
  git -C "$guard_external" commit -qam incoming
  git -C "$guard_external" push -q
}
guard_sync() {
  env -u DEV_REPOS -u DOTS_REPO -u NOTES_REPO -u NOTES_AGENT_REPO -u NOTES_WORKTREE_ROOT -u DOTS_SYNC_NOTES_ONLY \
    HOME="$guard_home" DOTS_REAL_HOME="$guard_home" XDG_STATE_HOME="$tmpdir/guard-state" NOTES_TASK_ENABLE_PRUNE=0 \
    "$@" "$script" --quiet 2>/dev/null
}
for override in "DOTS_REPO=$guard_dots" "NOTES_REPO=$guard_notes" \
  "NOTES_AGENT_REPO=$tmpdir/guard-agent" "NOTES_WORKTREE_ROOT=$tmpdir/guard-worktrees"; do
  guard_push
  guard_before=$(git -C "$guard_dots" rev-parse HEAD)
  [[ $override == DOTS_REPO=* ]] || guard_before=$(git -C "$guard_home/dev/repos/dots" rev-parse HEAD)
  guard_output=$(guard_sync "$override") || assertion_failed "sync failed with $override"
  if [[ $override == DOTS_REPO=* ]]; then guard_after=$(git -C "$guard_dots" rev-parse HEAD)
  else guard_after=$(git -C "$guard_home/dev/repos/dots" rev-parse HEAD); fi
  [[ "$guard_before" != "$guard_after" ]] || assertion_failed "sync did not do its Git work with $override"
  [[ "$guard_output" == *'warmup: skipped'* ]] || assertion_failed "sync against the real HOME started warmup with $override"
  [[ "$guard_output" == *'  links,skipped,'* ]] || assertion_failed "sync against the real HOME ran link setup with $override"
  [[ ! -e "$guard_ran" ]] || assertion_failed "setup ran against the real HOME with $override"
  # A child started by an older parent refuses too.
  env HOME="$guard_home" DOTS_REAL_HOME="$guard_home" XDG_STATE_HOME="$tmpdir/guard-state" "$override" \
    "$script" --warmup-child 2>/dev/null || assertion_failed "the warmup child failed with $override"
  [[ ! -e "$guard_ran" ]] || assertion_failed "the warmup child ran against the real HOME with $override"
done
# The same home with the canonical clones syncs as before: links, then warmup.
guard_push
guard_output=$(guard_sync) || assertion_failed 'the canonical sync failed'
[[ "$guard_output" == *'warmup: started'* && "$guard_output" == *'  links,ok,'* ]] ||
  assertion_failed 'the canonical sync did not run links and start warmup'
wait_for '[[ $(cat "$guard_ran" 2>/dev/null) == $'\''links\nwarmup setup\nwarmup update'\'' ]]'
wait_for '[[ ! -e "$tmpdir/guard-state/dots-sync/warmup-lock" && ! -e "$tmpdir/guard-state/dots-sync/lock" ]]'

# Missing repositories are intentionally harmless for a portable shell setup.
XDG_STATE_HOME="$tmpdir/missing-state" DOTS_REPO="$tmpdir/missing-dots" NOTES_REPO="$tmpdir/missing-notes" "$script" --quiet
