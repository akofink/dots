#!/usr/bin/env bash
# Remove blanket allow rules from Codex's host-local default.rules. Codex runs an
# allowed command outside the sandbox without review, and each of these prefixes
# runs any program it is given. The file is otherwise the operator's: only these
# exact lines go, and the previous content is kept beside it first.
set -euo pipefail

[[ $# -eq 1 ]] || { echo 'usage: codex-retire-rules.sh <default.rules>' >&2; exit 2; }
rules=$1
[[ -f "$rules" && ! -L "$rules" ]] || exit 0

retired=()
for name in command npm tmux; do
  retired+=(-e "prefix_rule(pattern=[\"$name\"], decision=\"allow\")")
done
grep -qxF "${retired[@]}" "$rules" || exit 0

# Codex loads *.rules only, so the backup is inert.
backup=$(mktemp "$rules.bak-$(date +%Y%m%d%H%M%S).XXXXXX")
cp -p "$rules" "$backup"
kept=$(mktemp "$rules.XXXXXX")
cp -p "$rules" "$kept"
# grep exits 1 when nothing is left, which is a valid result.
grep -vxF "${retired[@]}" "$rules" > "$kept" || [[ $? -eq 1 ]]
mv -f "$kept" "$rules"
echo "Removed blanket Codex allow rules from $rules; backup: $backup"
