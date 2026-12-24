#!/usr/bin/env bash
# Run the private notes checkout's tests that call the installed notes-task, against this tree's
# bin/notes-task.py, when that file differs from where this branch left origin/main. CI has no notes
# checkout, so there, and wherever it is missing, this says NOT RUN and passes.
# The checkout is ${NOTES_REPO:-${DEV_REPOS:-$HOME/dev/repos}/notes}, as in dots-sync.sh.
# DOTS_NOTES_TASK_CHANGED=0|1 (set by verify-staged.sh, whose snapshot has no Git) skips the detection.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd -P)

notes=${NOTES_REPO:-"${DEV_REPOS:-"$HOME/dev/repos"}/notes"}
if [[ ! -e "$notes/.git" ]]; then
  echo "NOT RUN: notes tests of notes-task: no notes checkout at $notes"
  exit 0
fi

changed=${DOTS_NOTES_TASK_CHANGED:-}
if [[ -z "$changed" ]]; then
  changed=1 # unknown: run
  if base=$(git -C "$root" merge-base HEAD origin/main 2>/dev/null) &&
    git -C "$root" diff --quiet "$base" -- bin/notes-task.py; then
    changed=0
  fi
fi
[[ "$changed" != 0 ]] || exit 0

# One turn for the whole loop, taken only if free: the suite before this may already have waited its
# share of the commit, and these run one at a time.
if [[ "${1:-}" != --in-turn ]]; then
  DOTS_NOTES_TASK_CHANGED=$changed TAKE_TURN_WAIT=0 exec "$root/bin/take-turn" -- \
    bash "$root/bin/check-notes-consumers.sh" --in-turn
fi

# Selected by what they name, so a new caller is picked up. They find the tool below HOME or on PATH,
# so both are pointed at this tree.
files=$(git -C "$notes" grep -l -F 'notes-task.py' -- 'agents/*test_*.py') || {
  echo "check-notes-consumers: no test in $notes/agents names notes-task.py; update this selection" >&2
  exit 1
}
home=$(mktemp -d)
trap 'rm -rf "$home"' EXIT
mkdir -p "$home/dev/repos" "$home/bin"
ln -s "$root" "$home/dev/repos/dots"
ln -s "$root/bin/notes-task.py" "$home/bin/notes-task"
failed=0
while IFS= read -r file; do
  echo "notes test: $file"
  HOME="$home" PATH="$home/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 python3 "$notes/$file" </dev/null || failed=1
done <<<"$files"
exit "$failed"
